"""Prove a real Relay source-index correction over the engineering API and Unix broker."""

import argparse
import json
from pathlib import Path
import re
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from backend.app import create_app
from scripts.accept_engineering import stop, value, wait_ready
from scripts.config import ROOT


SOURCE = "execution/source_index.py"
MANIFEST = """[project]
name = "relay-acceptance-sample"
dependencies = ["httpx>=0.28"]
[project.optional-dependencies]
dependencies = ["rich"]
test = ["pytest"]
"""
CHECK = """from pathlib import Path
import unittest

from execution.source_index import dependencies


class DependencyInventoryTest(unittest.TestCase):
    def test_required_and_optional_groups_survive(self):
        manifest = Path("pyproject.toml").read_bytes()
        report, = dependencies({"pyproject.toml": manifest})["manifests"]
        self.assertEqual([(row["name"], row["group"]) for row in report["dependencies"]],
                         [("httpx", "dependencies"), ("rich", "optional:dependencies"),
                          ("pytest", "test")])


if __name__ == "__main__":
    unittest.main()
"""


def exercise(args, root):
    if not re.fullmatch(r"[0-9a-f]{40}", args.base):
        raise ValueError("Provide the full, reviewed pre-fix Git commit")
    before = subprocess.check_output(["git", "show", f"{args.base}:{SOURCE}"], cwd=ROOT, timeout=5).decode()
    after = (ROOT / SOURCE).read_text()
    if before == after:
        raise RuntimeError("The reviewed baseline and candidate are identical")
    keys = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
    socket = root / "broker.sock"
    process = subprocess.Popen([
        sys.executable, "-m", "execution.broker", "--socket", str(socket), "--root", str(root / "broker"),
        "--image", args.image, "--engine", args.engine,
    ])
    try:
        wait_ready(process, socket.is_socket)
        app = create_app({**keys, "DATA_DIR": str(root / "state"), "RELAY_EXECUTION_SOCKET": str(socket)})
        with TestClient(app, headers={"Authorization": "Bearer " + keys["ADMIN_TOKEN"]}) as client:
            value(client.post("/api/projects", json={"id": "source-audit", "title": "Relay source audit"}))
            route = "/api/projects/source-audit/engineering"

            def action(operation, arguments=None, *, review=False):
                body = {"operation": operation, "arguments": arguments or {}}
                if review:
                    body["approval"] = value(client.post(route + "/approval", json=body))["approval"]
                return value(client.post(route + "/actions", json=body))

            imports = action("files.import", {"files": {SOURCE: before, "pyproject.toml": MANIFEST,
                                                        "test_dependency_inventory.py": CHECK}}, review=True)
            baseline_commit = action("git.commit", {"message": "Import reviewed Relay audit snapshot"}, review=True)
            symbol, = action("code.search", {"query": "_manifest", "kind": "symbol"})["matches"]
            if symbol["path"] != SOURCE:
                raise RuntimeError("Source search did not locate the manifest parser")
            path = {"path": SOURCE}
            current = action("files.read", path)
            command = {"argv": ["python", "-m", "unittest", "discover"]}
            baseline = action("terminal.run", command)
            if baseline["exit_code"] != 1 or "AssertionError" not in baseline["stderr"]:
                raise RuntimeError("The expected dependency inventory assertion did not fail on the baseline")
            worktree = action("git.worktree", {"name": "inventory-fix"}, review=True)["worktree"]
            edit = {**path, "worktree": worktree, "expected_sha256": current["sha256"], "content": after}
            preview = action("files.diff", edit)
            action("files.write", edit)
            diff = action("git.diff", {"worktree": worktree})["stdout"]
            candidate = action("terminal.run", {**command, "worktree": worktree})
            if (candidate["exit_code"] != 0 or "Ran 1 test" not in candidate["stderr"]
                    or preview["truncated"] or SOURCE not in diff or action("files.read", path) != current):
                raise RuntimeError("Candidate verification or isolation is incomplete")
            revision = action("git.commit", {"message": "Keep required dependencies when an extra shares their name",
                                             "worktree": worktree}, review=True)
            return {"baseline_source": args.base, "import": imports, "symbol": symbol, "baseline": baseline,
                    "candidate": candidate, "baseline_commit": baseline_commit["commit"],
                    "candidate_commit": revision["commit"], "original_unchanged": True, "diff": diff,
                    "execution": "authenticated application, real Unix broker, local Git and networkless OCI"}
    finally:
        stop(process)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--engine", choices=("docker", "podman"), default="docker")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="relay-repo-", dir="/tmp") as name:
        report = exercise(args, Path(name))
    args.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    receipt = args.output / "acceptance.json"
    receipt.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    (args.output / "candidate.patch").write_text(report["diff"])
    print(receipt)


if __name__ == "__main__":
    main()
