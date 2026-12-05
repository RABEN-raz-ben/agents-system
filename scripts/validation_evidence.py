"""Run a fixed validation gate and write a shareable receipt with allowlisted fields."""

import argparse
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import http.client
import json
import os
from pathlib import Path
import platform
import re
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
MODEL = "qwen2.5:7b"
COMMANDS = {
    "unit": ["-m", "scripts.test_offline", "unit"],
    "integration": ["-m", "scripts.test_offline", "integration", "--with-postgres"],
    "repository-fixture": ["-m", "unittest", "-v", "tests.test_repository_workflow.RepositoryWorkflowTests"],
    "managed-application": ["-m", "unittest", "-v", "tests.test_app_schema", "tests.test_app_runtime",
                            "tests.test_app_server", "tests.test_app_package", "tests.test_application_approvals",
                            "tests.test_application_workflow", "tests.test_managed_acceptance"],
    "project-skills": ["-m", "unittest", "-v", "tests.test_skill_acceptance", "tests.test_skills",
                       "tests.test_capability_workflows", "tests.test_bilingual_memory", "tests.test_memory_patterns",
                       "tests.test_automations_api", "tests.test_automation_state", "tests.test_automation_webhooks",
                       "tests.test_integrations", "tests.test_integration_providers", "tests.test_mcp"],
    "improvement-lab": ["-m", "unittest", "-v", "tests.test_lab_general", "tests.test_lab_config_experiments",
                        "tests.test_lab_config_release", "tests.test_lab_engineering", "tests.test_lab_research_assessment", "tests.test_lab_observations",
                        "tests.test_lab_model_policy", "tests.test_lab_lessons", "tests.test_lab_handoff",
                        "tests.test_lab_maintenance", "tests.test_lab_reviews", "tests.test_lab_evaluation"],
    "challenge-safety": ["-m", "unittest", "-v",
        "tests.test_ingress.IngressTests.test_browser_origins_authentication_and_denial_headers",
        "tests.test_tools.ToolTests.test_model_denials_fail_closed_before_tool_execution",
        "tests.test_tools.ToolTests.test_file_approval_one_shot_and_bound_to_identity",
        "tests.test_mcp.MCPTests.test_invalid_structured_result_and_secret_echo_fail_closed",
        "tests.test_mcp.MCPTests.test_finite_sse_parsing_and_no_server_initiated_requests",
        "tests.test_mcp.MCPTests.test_production_transport_denies_private_dns_answers",
        "tests.test_models.ModelTests.test_redirect_does_not_forward_prompt_or_key",
        "tests.test_execution_sandbox.SandboxPolicyTests.test_oci_inspection_blocks_unexpected_host_mount_before_start",
        "tests.test_repository_workflow.RepositoryWorkflowTests.test_untrusted_source_cannot_publish_or_write_primary",
        "tests.test_automations_api.SchedulerDefaultTests.test_fresh_and_restored_copies_require_an_admin_reenable_before_dispatch",
        "tests.test_lab_handoff.AutomationLabAPITests.test_reviewed_sunday_draft_only_enqueues_typed_intent"],
    "challenge-restart": ["-m", "unittest", "-v",
        "tests.test_api.APITests.test_conversation_stream_with_project_scope_followup_and_restart",
        "tests.test_app_package.PortableApplicationTests.test_offline_install_update_restart_and_recovery",
        "tests.test_capability_workflows.SkillRecoveryTests.test_process_death_after_skill_receipt_recovers_snapshot_without_duplicate_execution",
        "tests.test_repository_workflow.RepositoryWorkflowTests.test_restart_recovers_partial_candidate_and_charged_actions",
        "tests.test_integrations.IntegrationAPITests.test_restart_after_durable_write_claim_does_not_rearm_it"],
    "challenge-limits": ["-m", "unittest", "-v",
        "tests.test_engine.EngineTest.test_capacity_cancel_before_start_and_cancel_active",
        "tests.test_engine.EngineTest.test_timeout_aborts_every_worker_and_budget_exhaustion",
        "tests.test_automation_state.AutomationStateTests.test_queue_and_parallel_limits_and_global_cancel",
        "tests.test_automation_state.AutomationRunnerTests.test_monotonic_deadline_bounds_requeued_retry_even_after_wall_rollback",
        "tests.test_models.ModelTests.test_concurrent_reservations_and_cancellation",
        "tests.test_models.ModelTests.test_provider_overrun_is_charged_and_does_not_fallback",
        "tests.test_broker_admission.BrokerAdmissionTests.test_disconnect_discards_queued_requests_and_retains_active_capacity",
        "tests.test_execution_sandbox.BoundedSubprocessTests.test_output_timeout_and_cancel_are_distinct",
        "tests.test_development_sandbox.DevelopmentSandboxTests.test_unsupported_resources_or_unexpected_runtime_environment_refuse_before_code",
        "tests.test_lab_general.GeneralCycleTests.test_limits_are_enforced_and_expired_runs_do_not_publish_candidates"],
    "challenge-migration": ["-m", "unittest", "-v",
        "tests.test_conversation_runs.ConversationStorageTests.test_old_schema_upgrade_and_archive_preserves_original_for_rollback",
        "tests.test_engineering.EngineeringApiTests.test_v2_conversation_rows_upgrade_without_reclassifying_legacy_work",
        "tests.test_integrations.IntegrationBoundaryTests.test_v3_engineering_state_migrates_to_v4",
        "tests.test_project_memory.MemoryRecoveryTests.test_v4_integration_profile_is_preserved",
        "tests.test_automations_api.AutomationBackupTests.test_v5_memory_survives_v6_upgrade_and_automation_archive",
        "tests.test_capability_workflows.CapabilityMigrationTests.test_v6_snapshot_upgrades_and_reopens_prior_project_data",
        "tests.test_automations_api.SchedulerDefaultTests.test_existing_default_requires_persisted_administrator_authority"],
    "browser": ["tests/browser/run.py"],
    "container": ["-m", "scripts.validate_container"],
    "oci": ["-m", "scripts.test_offline", "container"],
    "real-model": ["-m", "scripts.benchmark", "--provider", "local", "--model", MODEL,
                   "--url", "http://127.0.0.1:11434/v1", "--mode", "tasks",
                   "--parallel", "1", "--repeat", "1", "--timeout", "90", "--require-exact"],
}
TIMEOUTS = {"challenge-safety": 180, "challenge-restart": 180, "challenge-limits": 180, "challenge-migration": 180,
            "improvement-lab": 300, "unit": 300, "integration": 900, "repository-fixture": 300, "managed-application": 300, "project-skills": 300, "browser": 1200,
            "container": 1500, "oci": 300, "real-model": 600}
UNITTEST_TIERS = {"challenge-safety", "challenge-restart", "challenge-limits", "challenge-migration",
                  "improvement-lab", "unit", "integration", "oci", "repository-fixture", "managed-application", "project-skills"}
EVIDENCE_CLASS = {
    "challenge-safety": "authenticated API, tool and scheduler denials, actual restore hold and fixture provider, MCP, model and OCI command responses",
    "challenge-restart": "same-directory Relay API restart, portable app worker restart, skill process death, SQLite checkpoints and simulated provider dispatch",
    "challenge-limits": "bounded SQLite queues, Unix socket admission, subprocess output and deadlines, model accounting and simulated engine resource inspection",
    "challenge-migration": "synthetic SQLite schemas v1 through v6 upgraded locally, legacy v7 scheduler authorization, preserved data and rollback checks",
    "improvement-lab": "actual deterministic planning, specialist routing, SQLite, scoped scheduling and private release staging; scripted model and sandbox transports for software patches and metadata fixtures",
    "oci": "isolated OCI parser and candidate retrieval with an immutable image",
    "unit": "offline unit checks",
    "integration": "offline integration and fixture transport",
    "repository-fixture": "repository message API, durable controller and broker with scripted model and command results",
    "managed-application": "actual SQLite migration, local HTTP workers, approval, restart and portable release; scripted application design",
    "project-skills": ("authenticated Relay APIs, project and global skills, verified workflow reuse, SQLite restart, "
                       "bilingual retrieval and scheduled delivery; injected GitHub, HTTP and MCP transports"),
    "container": "Compose persistence and restore with Mock generation",
    "browser": ("actual browser, Relay API and private managed app with SQLite, login, CRUD and additive migration; "
                "Mock or scripted generation, fixture egress, synthetic wheels and simulated repository/development commands"),
    "real-model": "Relay local task engine on four public exact-answer cases",
}


def git_value(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, stderr=subprocess.DEVNULL, timeout=10)


def revision():
    sha = git_value("rev-parse", "--verify", "HEAD").decode("ascii").strip()
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha):
        raise ValueError("A full Git revision is required")
    dirty = bool(git_value("status", "--porcelain=v1", "-z", "--untracked-files=normal"))
    return sha, dirty


def installed_model_digest():
    from lab.local_inventory import installed_identities

    return installed_identities("http://127.0.0.1:11434/v1", [MODEL]).get(MODEL)


def gate_environment():
    # Keep platform tooling, registry trust and managed proxies. Relay never needs
    # the caller's provider keys, role tokens, routing, database, or eval settings.
    names = ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "XDG_RUNTIME_DIR", "DOCKER_CONFIG",
             "PLAYWRIGHT_BROWSERS_PATH", "RELAY_TEST_PG_BIN", "NODE_EXTRA_CA_CERTS", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE",
             "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy")
    return {key: os.environ[key] for key in names if key in os.environ}


def run_gate(tier, env):
    """Retain only bounded result data. The private unlinked stream dies with the process."""
    offline = tier in UNITTEST_TIERS
    with tempfile.TemporaryFile() as stream:
        proc = subprocess.Popen(
            [sys.executable, *COMMANDS[tier]], cwd=ROOT, env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL if offline else stream,
            stderr=stream if offline else subprocess.DEVNULL, start_new_session=True,
        )
        try:
            code = proc.wait(timeout=TIMEOUTS[tier])
        except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
            # Let disposable servers and Compose clean up, then reap any surviving children.
            try:
                os.killpg(proc.pid, signal.SIGINT)
                proc.wait(timeout=20)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                pass
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
            if isinstance(exc, KeyboardInterrupt):
                raise
            return None, b""

        size = stream.tell()
        if tier == "real-model" and size > 131072:
            return code, b""
        stream.seek(0 if tier == "real-model" else max(0, size - 65536))
        return code, stream.read()


def unittest_counts(data):
    match = re.search(rb"^Ran (\d+) tests? in [\d.]+s\s*\n\s*(OK|FAILED)(?: \(([^)\n]+)\))?\s*\Z", data, re.M)
    if not match:
        raise ValueError("Missing unittest result")
    counts = {"run": int(match[1]), "skipped": 0, "errors": 0, "failures": 0}
    for part in (match[3] or b"").split(b", "):
        if not part:
            continue
        name, value = part.decode("ascii").split("=")
        if name not in counts or name == "run":
            raise ValueError("Unexpected unittest outcome")
        counts[name] = int(value)
    passed = match[2] == b"OK" and counts["run"] > 0 and not any(counts[k] for k in ("skipped", "errors", "failures"))
    return counts, passed


def unittest_failure_ids(data):
    # unittest's traceback headings name the test without copying its exception,
    # subtest values, source text or any streamed fixture content.
    pattern = re.compile(rb"^(FAIL|ERROR): (test_[A-Za-z0-9_]+) "
                         rb"\((tests[.][A-Za-z0-9_.]+[.]\2)\)(?: |$)", re.M)
    identifiers = []
    for match in pattern.finditer(data):
        name = match[3].decode("ascii")
        module = name.split(".")[1]
        if len(name) <= 180 and (ROOT / "tests" / f"{module}.py").is_file():
            row = {"id": name, "outcome": match[1].decode("ascii").lower()}
            if row not in identifiers:
                identifiers.append(row)
                if len(identifiers) == 20:
                    break
    return identifiers


def runtime_metadata(tier, data):
    # Child commands may log arbitrary strings. Copy only the selected version components and digest.
    version = rb"([0-9]{1,4}(?:\.[0-9]{1,5}){1,3})"
    if tier == "browser":
        match = re.search(rb"^RELAY_BROWSER_RUNTIME (Chrome|Chromium) " + version + rb" " + version + rb"$", data, re.M)
        if match:
            product, browser, cli = [part.decode("ascii") for part in match.groups()]
            return {"browser": product, "browser_version": browser, "playwright_cli": cli}
    else:
        match = re.search(rb"^RELAY_CONTAINER_RUNTIME " + version + rb" " + version + rb" (sha256:[0-9a-f]{64})$", data, re.M)
        if match:
            engine, compose, image = [part.decode("ascii") for part in match.groups()]
            return {"docker": engine, "compose": compose, "image_id": image}
    raise ValueError("Missing sanitized runtime identification")


def browser_failure_metadata(data):
    scenarios = {path.name for path in (ROOT / "tests/browser").glob("*.js")}
    stages = {b"runtime", b"server_start", b"server_restart", b"browser_open", b"browser_close",
              b"scenario", b"project_library", b"transport_ledger"}
    result = {}
    for match in re.finditer(rb"^RELAY_BROWSER_SCENARIO ([a-z-]+\.js)$", data, re.M):
        name = match[1].decode("ascii")
        if name in scenarios:
            result["last_scenario"] = name
    for match in re.finditer(rb"^RELAY_BROWSER_FAILURE ([a-z_]+) (-|[a-z-]+\.js)$", data, re.M):
        scenario = match[2].decode("ascii")
        if match[1] in stages and (scenario == "-" or scenario in scenarios):
            failure = {"stage": match[1].decode("ascii")}
            if scenario != "-":
                failure["scenario"] = scenario
            result["browser_failure"] = failure
            break  # A cleanup error must not replace the original failed stage.
    return result


def _count(row, key):
    value = row[key]
    if type(value) is not int or value < 0:
        raise ValueError("Invalid benchmark count")
    return value


def _zero_cost(row):
    value = row["cost_usd"]
    if type(value) not in (int, Decimal) or value < 0:
        raise ValueError("Invalid benchmark cost")
    return value == 0


def _invalid_constant(_value):
    raise ValueError("Invalid benchmark number")


def model_counts(data):
    from lab.local_inventory import unique_evidence_fields
    from orchestration.planning import EngineLimits
    from scripts.benchmark import CASES

    # Read costs exactly: a positive JSON decimal must never round down to free.
    try:
        result = json.loads(data, object_pairs_hook=unique_evidence_fields, parse_float=Decimal,
                            parse_constant=_invalid_constant)
    except (InvalidOperation, RecursionError):
        raise ValueError("Invalid benchmark JSON") from None
    if (type(result) is not dict or result.get("evidence_class") != "response_name_checked_local"
            or result["simulated"] is not False or _count(result, "schema") != 3 or _count(result, "repeat") != 1
            or (result["provider"], result["model"], result["mode"]) != ("local", MODEL, "tasks")):
        raise ValueError("Unexpected benchmark configuration")
    levels = result["levels"]
    if type(levels) is not list or len(levels) != 1:
        raise ValueError("Unexpected benchmark levels")
    level = levels[0]
    if type(level) is not dict or _count(level, "parallel") != 1:
        raise ValueError("Unexpected benchmark level")
    cases = level["cases"]
    if (type(cases) is not list or len(cases) != 4 or any(type(c) is not dict for c in cases)
            or {c["case"] for c in cases} != {"arithmetic", "hebrew", "extraction", "order"}):
        raise ValueError("Unexpected benchmark cohort")
    answers = {name: expected for name, _, expected in CASES}
    limits = EngineLimits()
    # This fixed workload requires reports from research, QA, engineering and the manager.
    required_calls = 4
    maximum_calls = required_calls * (limits.max_retries + 1)
    counts = {"submitted": len(cases), "completed": 0, "exact": 0, "calls": 0}
    totals = {"input_tokens": 0, "output_tokens": 0, "completed_output_tokens": 0}
    passed = _zero_cost(level)
    for case in cases:
        status = case["status"]
        observed = case["observed_answer"]
        expected = answers[case["case"]]
        error = case["error"]
        if (status not in ("completed", "failed") or type(observed) is not str or len(observed) > 140
                or case["expected"] != expected or (error is not None and (type(error) is not str or not error))
                or (status == "completed") != (error is None)):
            raise ValueError("Invalid benchmark case")
        completed = status == "completed"
        # The producer caps this diagnostic field at 140. A clipped prefix cannot prove an exact answer.
        exact = completed and len(observed) < 140 and observed.strip().casefold() == expected
        if case["correct"] is not exact:
            raise ValueError("Inconsistent benchmark grade")
        calls = _count(case, "calls")
        uncertain = _count(case, "uncertain_calls")
        if calls > maximum_calls or (completed and calls < required_calls) or uncertain > calls:
            raise ValueError("Impossible benchmark accounting")
        counts["completed"] += completed
        counts["exact"] += exact
        counts["calls"] += calls
        input_tokens = _count(case, "input_tokens")
        output_tokens = _count(case, "output_tokens")
        totals["input_tokens"] += input_tokens
        totals["output_tokens"] += output_tokens
        if completed:
            totals["completed_output_tokens"] += output_tokens
        zero_cost = _zero_cost(case)
        passed = passed and exact and uncertain == 0 and zero_cost
        if completed and (output_tokens == 0 or input_tokens + output_tokens > limits.max_tokens):
            raise ValueError("Inconsistent token accounting for a completed benchmark case")
    totals.update(submitted=counts["submitted"], completed=counts["completed"],
                  quality_exact=counts["exact"], quality_total=len(cases))
    if any(_count(level, key) != total for key, total in totals.items()):
        raise ValueError("Inconsistent benchmark totals")
    # Only evaluator-derived integer counts enter the shareable receipt.
    return counts, passed


def oci_environment(image):
    from execution.sandbox import ContainerSandbox

    sockets = (Path(f"/run/user/{os.getuid()}/docker.sock"), Path("/var/run/docker.sock"),
               Path("/run/codex-docker/docker.sock"))
    socket = next((path for path in sockets if path.is_socket()), sockets[0])
    sandbox = ContainerSandbox(image=image, socket_path=str(socket))
    sandbox.check_available()
    return {"RELAY_TEST_DOCKER_SOCKET": str(socket), "RELAY_TEST_PARSER_IMAGE": image,
            "RELAY_LAB_TEST_IMAGE": image, "RELAY_DYNAMIC_TEST_IMAGE": image,
            "RELAY_LEARNING_ARTIFACT_IMAGE": image, "RELAY_LEARNING_ARTIFACT_SOCKET": str(socket)}


def measure(tier, run_local_model=False, image=None):
    sha, dirty = revision()
    reproduce = ["python", "-m", "scripts.validation_evidence", tier, "--output", f"output/validation/{tier}.json"]
    if image:
        reproduce.extend(["--image", image])
    if run_local_model:
        reproduce.append("--run-local-model")
    started = time.monotonic()
    receipt = {
        "schema_version": 1, "suite": tier, "commit_sha": sha, "dirty_before": dirty,
        "started_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "environment": {"system": platform.system(), "architecture": platform.machine(),
                        "python": platform.python_version()},
        "evidence_class": EVIDENCE_CLASS[tier],
        "command": ["python", *COMMANDS[tier]], "reproduce": reproduce, "executed": False, "exit_code": None,
        "model": {"provider": "local", "name": MODEL, "digest": None, "fallback": None}
        if tier == "real-model" else {"provider": "mock/fixtures", "live_inference": False},
    }
    status = None
    env = gate_environment()
    if tier == "project-skills":
        receipt["runtime"] = {"sqlite": sqlite3.sqlite_version}
        receipt["provider_scope"] = {"external_requests": False, "production_credentials": False}
    if tier == "managed-application":
        receipt["model"] = {"provider": "scripted application responses", "live_inference": False}
        receipt["runtime"] = {"sqlite": sqlite3.sqlite_version}
        if platform.system() != "Linux" or not hasattr(os, "pidfd_open") or not hasattr(signal, "pidfd_send_signal"):
            status, receipt["reason"] = "BLOCKED", "linux_worker_supervision_unavailable"
        elif os.geteuid() == 0:
            status, receipt["reason"] = "BLOCKED", "unprivileged_linux_account_required"
        elif sqlite3.sqlite_version_info < (3, 37):
            status, receipt["reason"] = "BLOCKED", "sqlite_strict_tables_unavailable"
    if tier == "oci":
        from execution.sandbox import SandboxError

        receipt["image_id"] = image
        if image is None:
            status, receipt["reason"] = "BLOCKED", "immutable_image_id_required"
        else:
            try:
                env.update(oci_environment(image))
            except SandboxError as exc:
                blockers = {
                    "Container engine lacks required isolation or cgroup v2 limits": "required_oci_isolation_or_cgroups_unavailable",
                    "The pinned sandbox image is unavailable locally": "execution_image_missing",
                    "The configured local Docker socket is unavailable": "local_docker_socket_unavailable",
                }
                status, receipt["reason"] = "BLOCKED", blockers.get(str(exc), "local_engine_isolation_or_image_unavailable")
    if tier == "real-model":
        try:
            receipt["model"]["digest"] = installed_model_digest()
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, AttributeError):
            pass
        if not receipt["model"]["digest"]:
            status, receipt["reason"] = "BLOCKED", "installed_loopback_model_unavailable"
        elif not run_local_model:
            status, receipt["reason"] = "BLOCKED", "local_model_run_requires_opt_in"
    if status is None:
        receipt["executed"] = True
        code, data = run_gate(tier, env)
        receipt["exit_code"] = code
        if tier == "browser" and code == 1:
            receipt.update(browser_failure_metadata(data))
        if tier == "container" and code:
            stages = re.findall(rb"^RELAY_CONTAINER_STAGE (compose_limits|image_build|persistence_restore)$", data, re.M)
            if stages:
                receipt["container_failure_stage"] = stages[-1].decode("ascii")
        if code is None:
            status, receipt["reason"] = "FAILED", "test_timeout"
        elif code == 2 and tier in {"browser", "container"}:
            status, receipt["reason"] = "BLOCKED", "missing_runtime_prerequisite"
        else:
            passed = code == 0
            if tier in UNITTEST_TIERS or tier == "real-model":
                try:
                    counts, assertions_passed = (model_counts if tier == "real-model" else unittest_counts)(data)
                    receipt["counts"] = counts
                    passed = passed and assertions_passed
                    if tier in UNITTEST_TIERS and not passed:
                        failures = unittest_failure_ids(data)
                        if failures:
                            receipt["failing_tests"] = failures
                except (KeyError, ValueError, TypeError):
                    passed = False
                    receipt["reason"] = "missing_or_invalid_result_summary"
            elif passed:
                try:
                    receipt["runtime"] = runtime_metadata(tier, data)
                except ValueError:
                    passed = False
                    receipt["reason"] = "missing_runtime_identification"
            if tier == "real-model" and passed:
                try:
                    same_model = installed_model_digest() == receipt["model"]["digest"]
                except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, AttributeError):
                    same_model = False
                if not same_model:
                    passed = False
                    receipt["reason"] = "model_revision_changed_or_unavailable_after_run"
            status = "VERIFIED" if passed else "FAILED"
    final_sha, receipt["dirty_after"] = revision()
    if final_sha != sha:
        status, receipt["reason"] = "FAILED", "revision_changed_during_run"
    elif status == "VERIFIED" and not dirty and receipt["dirty_after"]:
        status, receipt["reason"] = "FAILED", "worktree_changed_during_run"
    receipt.update(status=status, duration_seconds=round(time.monotonic() - started, 3))
    return receipt


def write_receipt(path, receipt):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        temp = Path(tmp.name)
        try:
            json.dump(receipt, tmp, indent=2)
            tmp.write("\n")
            tmp.flush()
            os.link(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=COMMANDS)
    parser.add_argument("--output", type=Path, required=True, help="Fresh filename for the sanitized JSON receipt. Existing files and links are preserved.")
    parser.add_argument("--run-local-model", action="store_true", help="Exercise the installed loopback model")
    parser.add_argument("--image", help="Immutable ID of the already installed OCI execution image")
    args = parser.parse_args()
    if args.image is not None and (args.suite != "oci" or not re.fullmatch(r"sha256:[0-9a-f]{64}", args.image)):
        parser.error("--image requires the oci suite and an immutable sha256 image ID")
    if args.run_local_model and args.suite != "real-model":
        parser.error("--run-local-model requires the real-model suite")
    if os.path.lexists(args.output):
        parser.exit(1, "Choose a fresh --output filename. The existing entry was preserved.\n")
    receipt = measure(args.suite, args.run_local_model, args.image)
    try:
        write_receipt(args.output, receipt)
    except FileExistsError:
        parser.exit(1, "Another writer used this filename. The existing entry was preserved.\n")
    print(f"{args.suite} {receipt['status']} {receipt.get('reason', '')}".rstrip())
    return {"VERIFIED": 0, "FAILED": 1, "BLOCKED": 2}[receipt["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
