"""Check authenticated local readiness; optionally verify a synthetic real-inference task."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import platform
import shutil
import signal
import sqlite3
import subprocess
import time
import httpx

from scripts.config import ROOT, load_env


def _linux_process_controls():
    """Check the worker's identity and signalling primitives on the current process."""
    from execution.app_runtime import _identity

    try:
        pid = os.getpid()
        _identity(pid)
        fd = os.pidfd_open(pid)
        try:
            signal.pidfd_send_signal(fd, 0)  # Existence and permission check only.
        finally:
            os.close(fd)
        # PR_GET_NO_NEW_PRIVS queries the kernel; the worker sets it at startup.
        zero = ctypes.c_ulong(0)
        return ctypes.CDLL(None).prctl(39, zero, zero, zero, zero) in (0, 1)
    except (AttributeError, OSError, ValueError, IndexError):
        return False


def managed_acceptance_host(cli):
    """Inspect prerequisites for the native CRM worker and its independent browser grader."""
    system = platform.system()
    machine = platform.machine()
    isolation = {
        "non_root": os.geteuid() != 0,
        "sqlite_strict": sqlite3.sqlite_version_info >= (3, 37),
        "linux_process_controls": system == "Linux" and _linux_process_controls(),
    }
    node = shutil.which("node")
    installed_cli = shutil.which(cli)
    chrome = any(shutil.which(name) for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"))
    tools = {"node": bool(node), "chromium": chrome, "cli": bool(installed_cli), "pinned_dependencies": False}
    if node and installed_cli:
        grader = ROOT / "tests/browser/managed_crm_acceptance.cjs"
        try:
            result = subprocess.run(
                [node, str(grader), "--check-installed", str(Path(installed_cli).resolve(strict=True))],
                env={"PATH": os.environ.get("PATH", "")}, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4, check=False,
            )
            tools["pinned_dependencies"] = result.returncode == 0
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            pass
    blockers = []
    if system != "Linux":
        blockers.append("unsupported_platform")
    elif not all(isolation.values()):
        blockers.append("managed_isolation_unavailable")
    if not all(tools.values()):
        blockers.append("browser_tools_unavailable")
    return {
        "platform": {"system": system if system in ("Linux", "Darwin") else "other",
                     "architecture": machine if machine in ("arm64", "aarch64", "x86_64") else "other"},
        "isolation": isolation, "browser": tools, "blockers": blockers,
    }


def check(client, inference=False, timeout=120):
    readiness = client.get("/api/readiness").raise_for_status().json()
    if not inference:
        return readiness
    models = client.get("/api/session").raise_for_status().json()["models"]
    if models["provider"] != "local" or models["fallback"] or any(p != "local" for p in models["routes"].values()):
        raise ValueError("Inference check requires local-only routing and empty fallback")
    receipt = client.post("/api/tasks", json={"prompt": "Return the sum of 12 and 3.",
                          "workers": ["quality_assurance"], "project": "server-check"}).raise_for_status().json()
    path = "/api/tasks/" + receipt["id"]
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get(path).raise_for_status().json()
        if job["status"] not in {"queued", "running"}:
            break
        time.sleep(1)
    else:
        client.post(path + "/cancel")
        raise TimeoutError("Deadline exceeded for " + receipt["id"])
    calls = [e["detail"] for e in client.get(path + "/events").raise_for_status().json() if e["kind"] == "model.call"]
    if job["status"] != "completed" or not job["result"] or not calls or any(
            c["provider"] != "local" or c["simulated"] for c in calls):
        raise ValueError("Local inference acceptance failed for " + receipt["id"])
    return {**readiness, "task": receipt["id"], "models": sorted({c["model"] for c in calls}),
            "calls": len(calls), "usage": job["usage"], "summary": job["result"].splitlines()[0]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8780)
    parser.add_argument("--inference", action="store_true", help="Submit one synthetic local task")
    parser.add_argument("--quiet", action="store_true", help="Print only failures")
    parser.add_argument("--timeout", type=int, default=120)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or not 1 <= args.timeout <= 900:
        parser.error("Invalid port or timeout")
    load_env()
    key = os.environ.get("OPERATOR_TOKEN" if args.inference else "VIEWER_TOKEN")
    if not key:
        parser.exit(1, "Matching role key missing\n")
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{args.port}", trust_env=False, timeout=8,
                          headers={"Authorization": "Bearer " + key}) as client:
            result = check(client, args.inference, args.timeout)
            if not args.quiet:
                print(json.dumps(result, ensure_ascii=True))
    except (ValueError, httpx.HTTPError, TimeoutError) as error:
        parser.exit(1, f"Check failed: {error}\n")


if __name__ == "__main__":
    main()
