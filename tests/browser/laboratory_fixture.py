"""Exercise the normal lab CLI plus controlled failure cases in a separate disposable ledger."""

import asyncio
import json
from pathlib import Path
import subprocess
import sys
import socket

from lab.state import LabLedger


SENTINEL = "PRIVATE-LAB-FIXTURE-MUST-STAY-IN-LEDGER"


def export_fixture(home, destination, env):
    root = Path(__file__).resolve().parents[2]

    def cli(*args):
        out = subprocess.run([sys.executable, "-m", "lab", "--home", str(home), *args], cwd=root, env=env,
                             check=True, text=True, capture_output=True, timeout=100)
        return json.loads(out.stdout)

    result = cli("investigate")
    verdicts = {row["kind"]: row["verdict"] for row in result["candidates"]}
    if verdicts != {"workflow": "regressed", "routing": "qualified_for_review"}:
        raise RuntimeError("The workflow regression veto or the routing qualification changed")
    # A private, bound but non-listening port keeps the genuine inventory check reproducibly unavailable.
    with socket.socket() as unavailable:
        unavailable.bind(("127.0.0.1", 0))
        model = cli("model-study", "--model", "missing-browser-study", "--model-url",
                    f"http://127.0.0.1:{unavailable.getsockname()[1]}/v1")
    if model["verdict"] != "blocked" or model.get("inference_calls") != 0:
        raise RuntimeError("The model preflight did not stop before inference")
    from lab.pipeline import run_pilot
    from lab.workspace import CandidateWorkspace
    from tests.test_lab_engineering import CheckFixture, ModelFixture, make_source

    source = home / "private-software-fixture"
    source.mkdir(mode=0o700)
    repo, base, _ = make_source(source)
    with LabLedger(home) as ledger:
        software = asyncio.run(run_pilot(ledger, CandidateWorkspace(repo, base, source / "worktrees"), CheckFixture(),
                                         engineering_gateway=ModelFixture().gateway()))
        if software["verdict"] == "qualified_for_review":
            raise RuntimeError("Fixture-authored software qualified for review")
        missing_runtime = ledger.begin("improvement")
        ledger.finish(missing_runtime, {"verdict": "blocked", "reason": "sandbox_unavailable", "private": SENTINEL}, failed=True)
        failed = ledger.begin("general-improvement", inputs={"private": SENTINEL})
        ledger.checkpoint(failed, "observe", {"note": SENTINEL})
        ledger.finish(failed, {"verdict": "failed", "error": SENTINEL}, failed=True)
        rejected = ledger.begin("general-improvement")
        candidate = {"id": "a" * 64, "kind": "routing", "verdict": "regressed", "baseline": 3,
                     "candidate": 4, "cohort": 4, "regressions": 1, "private": SENTINEL}
        ledger.checkpoint(rejected, "compare", {"private": SENTINEL})
        ledger.finish(rejected, {"verdict": "regressed", "candidates": [candidate]},
                      learning=("regressed", {"qualified": 0, "rejected": 1, "reproduced": 1, "private": SENTINEL}))
    cli("export-reviews", str(destination))
    raw = Path(destination).read_text()
    snapshot = json.loads(raw)
    if SENTINEL in raw or len(snapshot["learnings"]) != 2 or len(snapshot["experiments"]) != 3:
        raise RuntimeError("Invalid browser lab projection")
    if snapshot["version"] != 3 or len(snapshot["studies"]) != 3:
        raise RuntimeError("Model or software study missing from projection")
    return {"run": result["run_id"], "candidates": result["candidates"], "failed": failed, "rejected": rejected,
            "model": model["run_id"], "software": software["run_id"],
            "missing_runtime": missing_runtime}
