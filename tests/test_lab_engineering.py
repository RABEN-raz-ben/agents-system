"""Real repository controller, broker and review pipeline with explicit model/OCI fixtures."""

import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx

from execution.protocol import ExecutionError
from execution.sandbox import ContainerSandbox, SandboxResult
from lab.engineering_candidates import MODULE, SOURCE, TEST, generate_candidate
from lab.pipeline import run_pilot
from lab.state import LabLedger
from lab.workspace import CandidateWorkspace
from models import Gateway
from orchestration.reports import InvalidReport
from tests.test_lab_workspace import make_source


REPLACEMENT = r'return text.casefold().replace("\u05b9", "")'


class ModelFixture:
    def __init__(self, destination=MODULE, replacement=REPLACEMENT):
        self.destination, self.replacement = destination, replacement
        self.observations = []

    async def reply(self, request):
        assert request.url.host == "127.0.0.1" and request.url.path == "/v1/chat/completions"
        payload = json.loads(json.loads(request.content)["messages"][-1]["content"])
        self.observations.append(payload)
        if payload["stage"] == "plan":
            result = {"plan": ["Inspect the normalizer", "Change the pure function", "Check the public cases"]}
        elif len(self.observations) == 2:
            result = {"action": "read", "path": MODULE}
        else:
            result = {"action": "patch", "edits": [{"path": self.destination, "search": "return text.casefold()",
                                                    "replacement": self.replacement}]}
        return httpx.Response(200, json={"model": "fixture-local", "choices": [{"message": {"content": json.dumps(result)}}],
                                        "usage": {"prompt_tokens": 60, "completion_tokens": 30}})

    def gateway(self, **options):
        env = {"MODEL_PROVIDER": "local", "MODEL_LOCAL_URL": "http://127.0.0.1:1/v1", "MODEL_LOCAL_NAME": "fixture-local",
               "MODEL_LOCAL_REQUIRE_RESPONSE_MODEL": "1", **options}
        return Gateway.from_env(env, transport=httpx.MockTransport(self.reply))


class CheckFixture:
    simulated = True
    image = "sha256:" + "c" * 64

    def __init__(self):
        self.seen = []

    def run(self, files, argv, **kwargs):
        self.seen.append(set(files))
        if argv == ("python", "-m", "unittest", "discover"):
            assert set(files) == {MODULE, TEST}
            run = files[TEST].count(b"    def test_")
            failed = int(files[MODULE] == SOURCE and b"test_optional_marks" in files[TEST])
            status = "FAILED (failures=1)" if failed else "OK"
            summary = f"\n----------------------------------------------------------------------\nRan {run} tests in 0.01s\n\n{status}\n"
            return SandboxResult(failed, "", summary, {}, 1)
        assert argv == ("python", "runner.py") and set(files) == {"candidate.py", "runner.py", "observations.json"}
        rows = json.loads(files["observations.json"])
        assert all("expected" not in row for row in rows)
        return SandboxResult(0, "", "", {"rankings.json": json.dumps({row["id"]: [] for row in rows}).encode()}, 1)


class LabEngineeringTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.repo, base, self.baseline = make_source(root)
        self.workspace = CandidateWorkspace(self.repo, base, root / "worktrees")
        self.sandbox = CheckFixture()

    async def test_controller_generates_scoped_private_patch_and_receipt(self):
        fixture = ModelFixture()
        outcome = await generate_candidate(self.workspace, self.sandbox, fixture.gateway())
        evidence = outcome.evidence
        self.assertEqual((evidence["method"], evidence["model_source"], evidence["runtime"]),
                         ("relay_repository_agent", "deterministic_fixture", "simulated_fixture"))
        self.assertEqual(evidence["tests"]["run"], 4)
        self.assertEqual(evidence["calls"], 3)
        self.assertEqual(evidence["budget"]["cost_usd"], 0)
        self.assertEqual(set(self.workspace.root.iterdir()), set())
        with self.workspace.prepare(outcome.source) as candidate:
            self.assertEqual(candidate.receipt()["candidate_sha256"], evidence["candidate_sha256"])
            self.assertIn(b"memory/retrieval.py", candidate.patch)
            self.assertIn(REPLACEMENT.encode(), candidate.patch)
        self.assertEqual((self.repo / "memory/retrieval.py").read_bytes(), self.baseline)
        self.assertEqual(subprocess.check_output(["git", "-C", str(self.repo), "status", "--porcelain"]), b"")
        context = json.dumps(fixture.observations)
        for private in ("separate.py", "EXACT = 4", "integration-credentials", str(self.repo), "rankings.json", "observations.json"):
            self.assertNotIn(private, context)

    async def test_out_of_scope_edits_and_unsupported_runtime_fail_closed(self):
        for path in (TEST, "lab/release.py"):
            with self.subTest(path=path), self.assertRaises((ExecutionError, InvalidReport)):
                await generate_candidate(self.workspace, self.sandbox, ModelFixture(path).gateway())
        for replacement in ('return sorted(text)', 'global counter\n    return text', 'return open("report.json")',
                            'return text\n\n\ndef helper():\n    return 1', 'return text * 1000'):
            with self.subTest(source=replacement), self.assertRaises((ExecutionError, InvalidReport)):
                await generate_candidate(self.workspace, self.sandbox, ModelFixture(replacement=replacement).gateway())
        with self.assertRaisesRegex(ValueError, "OCI"):
            await generate_candidate(self.workspace, object(), ModelFixture().gateway())
        with self.assertRaises(ValueError):
            await generate_candidate(self.workspace, self.sandbox, ModelFixture().gateway(MODEL_FALLBACK="mock"))
        self.assertFalse(self.sandbox.seen)
        self.assertEqual(set(self.workspace.root.iterdir()), set())

    async def test_unicode_filter_is_accepted_as_a_model_generated_alternative(self):
        alternative = r'return "".join(c for c in text.casefold() if not "\u0591" <= c <= "\u05bd")'
        result = await generate_candidate(self.workspace, self.sandbox, ModelFixture(replacement=alternative).gateway(),
                                          category="retrieval_recall")
        self.assertIn(alternative.encode(), result.source)
        self.assertEqual(result.evidence["tests"]["run"], 3)

    async def test_missing_installed_model_blocks_before_inference_or_container_start(self):
        gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "absent-model",
                                   "MODEL_LOCAL_URL": "http://127.0.0.1:1/v1", "MODEL_LOCAL_REQUIRE_RESPONSE_MODEL": "1"})
        # The missing inventory must end the attempt before any engine operation is possible.
        sandbox = object.__new__(ContainerSandbox)
        with patch("lab.engineering_candidates.installed_identities", return_value={}) as inventory, \
                patch.object(gateway, "generate") as generate, patch.object(sandbox, "check_available") as inspect:
            with self.assertRaises(ExecutionError) as caught:
                await generate_candidate(self.workspace, sandbox, gateway)
            self.assertEqual(caught.exception.code, "model_unavailable")
            inventory.assert_called_once_with(gateway.settings.local_url, ["absent-model"])
            inspect.assert_not_called()
            generate.assert_not_called()

    async def test_normalization_anchor_cannot_move_to_another_function(self):
        drifted = self.baseline.replace(b"def tokens(text):", b"def tokens(text):\n    return []\n\ndef unrelated(text):")
        fixture = ModelFixture()
        with patch.object(self.workspace, "baseline", return_value=drifted), self.assertRaises(ValueError):
            await generate_candidate(self.workspace, self.sandbox, fixture.gateway())
        self.assertFalse(fixture.observations)
        self.assertFalse(self.sandbox.seen)

    async def test_normal_pilot_drafts_local_artifacts_with_fixture_attribution(self):
        root = Path(self.tmp.name)
        with LabLedger(root / "lab-home") as ledger:
            fixture = ModelFixture()
            result = await run_pilot(ledger, self.workspace, self.sandbox, engineering_gateway=fixture.gateway())
            report_path = Path(result["report"])
            report = json.loads(report_path.read_text())
            self.assertEqual(report["generation"]["model_source"], "deterministic_fixture")
            self.assertEqual(report["generation"]["runtime"], "simulated_fixture")
            self.assertEqual(report["publication"], "local_draft")
            self.assertNotEqual(report["verdict"], "qualified_for_review")
            self.assertTrue((report_path.parent / "candidate.patch").is_file())
            self.assertTrue((report_path.parent / "PR.md").is_file())
            self.assertFalse(json.loads((report_path.parent / "evaluation.json").read_text())["qualified_for_review"])
            self.assertEqual(ledger.learning_history(), [])
        self.assertEqual((self.repo / "memory/retrieval.py").read_bytes(), self.baseline)
