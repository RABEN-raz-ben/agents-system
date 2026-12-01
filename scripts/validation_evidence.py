"""Run a fixed validation gate and write a shareable receipt with allowlisted fields."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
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
    "integration": ["-m", "scripts.test_offline", "integration"],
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
    "browser": ["tests/browser/run.py"],
    "container": ["-m", "scripts.validate_container"],
    "oci": ["-m", "scripts.test_offline", "container"],
    "real-model": ["-m", "scripts.benchmark", "--provider", "local", "--model", MODEL,
                   "--url", "http://127.0.0.1:11434/v1", "--mode", "tasks",
                   "--parallel", "1", "--repeat", "1", "--timeout", "90", "--require-exact"],
}
TIMEOUTS = {"improvement-lab": 300, "unit": 300, "integration": 900, "repository-fixture": 300, "managed-application": 300, "project-skills": 300, "browser": 1200,
            "container": 1500, "oci": 300, "real-model": 600}
UNITTEST_TIERS = {"improvement-lab", "unit", "integration", "oci", "repository-fixture", "managed-application", "project-skills"}
EVIDENCE_CLASS = {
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
    # The operator's fixed loopback inventory is read-only. Never follow redirects or pull a model.
    with closing(http.client.HTTPConnection("127.0.0.1", 11434, timeout=2)) as connection:
        connection.request("GET", "/api/tags")
        response = connection.getresponse()
        payload = response.read(65537)
        if response.status != 200 or len(payload) > 65536:
            return None
    for item in json.loads(payload)["models"]:
        if item.get("name") == MODEL and isinstance(item.get("digest"), str):
            digest = item["digest"].removeprefix("sha256:")
            if re.fullmatch(r"[0-9a-f]{64}", digest) and not item.get("remote_model") and not item.get("remote_host"):
                return "sha256:" + digest
    return None


def gate_environment():
    # Keep platform tooling, registry trust and managed proxies. Relay never needs
    # the caller's provider keys, role tokens, routing, database, or eval settings.
    names = ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "XDG_RUNTIME_DIR", "DOCKER_CONFIG",
             "PLAYWRIGHT_BROWSERS_PATH", "NODE_EXTRA_CA_CERTS", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE",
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


def model_counts(data):
    result = json.loads(data)
    if result["simulated"] is not False or (result["provider"], result["model"], result["mode"]) != ("local", MODEL, "tasks"):
        raise ValueError("Unexpected benchmark configuration")
    level, = result["levels"]
    cases = level["cases"]
    # No prompts, model text, resource names, or fixture answers enter the receipt.
    counts = {"submitted": len(cases), "completed": sum(c["status"] == "completed" for c in cases),
              "exact": sum(c["correct"] is True for c in cases), "calls": sum(int(c["calls"]) for c in cases)}
    passed = (counts["submitted"] == counts["completed"] == counts["exact"] == 4
              and {c["case"] for c in cases} == {"arithmetic", "hebrew", "extraction", "order"}
              and all(c["calls"] > 0 and c["uncertain_calls"] == 0 and c["cost_usd"] == 0 for c in cases))
    return counts, passed


def oci_environment(image):
    from execution.sandbox import ContainerSandbox

    sockets = (Path(f"/run/user/{os.getuid()}/docker.sock"), Path("/var/run/docker.sock"),
               Path("/run/codex-docker/docker.sock"))
    socket = next((path for path in sockets if path.is_socket()), sockets[0])
    sandbox = ContainerSandbox(image=image, socket_path=str(socket))
    sandbox.check_available()
    return {"RELAY_TEST_DOCKER_SOCKET": str(socket), "RELAY_TEST_PARSER_IMAGE": image, "RELAY_LAB_TEST_IMAGE": image}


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
