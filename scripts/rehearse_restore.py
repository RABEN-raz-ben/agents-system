"""Rehearse a Compose restore with two disposable Mock projects."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import time

import httpx

from scripts.check_server import check
from scripts.config import ROOT


def main(argv=None, *, validation_env=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="Run disposable local Docker fixtures")
    image_source = parser.add_mutually_exclusive_group()
    image_source.add_argument("--from-revision", help="Build the source from this reviewed local Git commit")
    image_source.add_argument("--image", help="Use this already built, verified image ID for both fixtures without pulls")
    args = parser.parse_args(argv)
    if not args.run:
        print("Use --run to create two disposable Mock projects and verify recovery.")
        return
    if args.image and not re.fullmatch(r"sha256:[0-9a-f]{64}", args.image):
        parser.error("--image requires an exact local image ID")
    os.umask(0o077)
    first = "relay-drill-" + secrets.token_hex(6)
    second = first + "-restore"
    env = dict(validation_env) if validation_env is not None else {
        k: v for k, v in os.environ.items()
        if not k.startswith(("MODEL_", "COMPOSE_", "TASK_", "RELAY_", "DOCKER_HOST", "DOCKER_CONTEXT"))
    }
    env.update({r + "_TOKEN": secrets.token_urlsafe(40) for r in ("ADMIN", "VIEWER", "OPERATOR")})
    env.update(COMPOSE_DISABLE_ENV_FILE="1", RELAY_PORT="0", MODEL_PROVIDER="mock", MODEL_MOCK_DELAY_MS="10",
               RELAY_AUTOMATIONS_DISABLED="1")

    def cmd(*args, check=True, capture=False):
        return subprocess.run(args, cwd=ROOT, env=env, check=check, text=True, capture_output=capture)

    endpoint = cmd("docker", "context", "inspect", "--format", '{{.Endpoints.docker.Host}}', capture=True).stdout.strip()
    if not endpoint.startswith("unix://"):
        parser.exit(1, "Select a local Unix-socket Docker daemon before running this drill.\n")
    if args.image:
        image = cmd("docker", "image", "inspect", "--format", "{{.Id}}", args.image, capture=True, check=False)
        if image.returncode or image.stdout.strip() != args.image:
            parser.exit(1, "The reviewed image is unavailable locally.\n")
    source_manifest = ROOT / "compose.yaml"
    def compose(project, *args, **kw):
        manifest = source_manifest if project == first else ROOT / "compose.yaml"
        return cmd("docker", "compose", "-f", str(manifest), "-p", project, *args, **kw)

    def connect(project):
        addr = compose(project, "port", "app", "8780", capture=True).stdout.strip()
        if not addr.startswith("127.0.0.1:"):
            raise RuntimeError("App must be published only on loopback")
        return httpx.Client(base_url="http://" + addr, headers={"Authorization": "Bearer " + env["OPERATOR_TOKEN"]},
                            trust_env=False, timeout=8)

    def transfer(action, project, dest, **kw):
        return cmd(sys.executable, "-m", "scripts.compose_state", action, "--project", project, str(dest), **kw)

    resource = "/api/projects/drill/files"
    file_path = {"path": "proof.txt"}
    file_text = "עותק עצמאי\nrecovery drill\n"
    with TemporaryDirectory(prefix="relay-drill-") as work:
        snapshot = Path(work) / "backup"
        try:
            if args.image:
                for project in (first, second):
                    cmd("docker", "tag", args.image, project + "-app")
                print("Prebuilt image", args.image, flush=True)
            elif args.from_revision:
                oid = cmd("git", "rev-parse", "--verify", "--end-of-options",
                          args.from_revision + "^{commit}", capture=True).stdout.strip()
                source = Path(work) / "previous"
                source.mkdir()
                bundle = Path(work) / "source.tar"
                cmd("git", "archive", "--format=tar", "-o", str(bundle), oid)
                with tarfile.open(bundle) as tar:
                    tar.extractall(source, filter="data")
                source_manifest = source / "compose.yaml"
                compose(first, "build", "app")
                compose(second, "build", "app")
                print("Source release", oid, flush=True)
            else:
                compose(first, "build", "app")
                cmd("docker", "tag", first + "-app", second + "-app")
            compose(first, "up", "--no-build", "--pull", "never", "-d", "--wait", "app")
            if validation_env is not None:
                def smoke(*arguments):
                    with connect(first) as client:
                        return cmd(sys.executable, "-m", "scripts.smoke", "--no-env-file",
                                   "--port", str(client.base_url.port), *arguments, capture=True).stdout

                original = json.loads(smoke())
                compose(first, "up", "--no-build", "--pull", "never", "--force-recreate", "-d", "--wait", "app")
                smoke("--verify-task", original["task"], "--result-sha256", original["result_sha256"])
                print("Verified Mock task digest after container replacement", flush=True)
            with connect(first) as c:
                c.post(resource, json={**file_path, "content": file_text}).raise_for_status()
                receipt = c.post("/api/tasks", json={"project": "drill", "prompt": "Compare two local backup strategies."})
                receipt.raise_for_status()
                url = "/api/tasks/" + receipt.json()["id"]
                for _ in range(100):
                    reply = c.get(url).raise_for_status().json()
                    if reply["status"] not in ("running", "queued"):
                        break
                    time.sleep(.1)
                if reply["status"] != "completed":
                    raise RuntimeError("Source task did not complete")
                digest = hashlib.sha256(reply["result"].encode()).hexdigest()
            compose(first, "stop", "app")
            transfer("export", first, snapshot)
            transfer("import", second, snapshot)
            refused = transfer("import", second, snapshot, check=False, capture=True)
            if not refused.returncode or "State volume is occupied" not in refused.stderr:
                raise RuntimeError("Duplicate restore did not refuse the occupied volume")
            compose(second, "up", "--no-build", "--pull", "never", "-d", "--wait", "app")
            for project in (second, first):
                if project == first:
                    compose(second, "stop", "app")
                    compose(first, "up", "--no-build", "--pull", "never", "-d", "--wait", "app")
                with connect(project) as c:
                    c.get("/healthz").raise_for_status()
                    if project == second or not args.from_revision:
                        ready = check(c)
                        if not ready["scheduler"]["ready"] or ready["database"] != "readable":
                            raise RuntimeError("Restored installation is not ready")
                    result = c.get(url).raise_for_status().json()["result"]
                    file = c.post(resource + "/read", json=file_path).raise_for_status().json()
                    if hashlib.sha256(result.encode()).hexdigest() != digest or file["content"] != file_text:
                        raise RuntimeError("Restored task or file differs from source")
            print(f"Verified target and rollback source over HTTP. Task SHA-256 {digest}")
        finally:
            for project in (second, first):
                compose(project, "down", "--volumes", check=False)
                image = project + "-app:latest"
                if not cmd("docker", "image", "inspect", "--format", "{{.Id}}", image,
                           capture=True, check=False).returncode:
                    cmd("docker", "image", "rm", image)


if __name__ == "__main__":
    main()
