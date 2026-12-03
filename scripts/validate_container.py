"""Validate Compose limits, a disposable Mock installation and its volume restore."""

import argparse
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from scripts.config import ROOT, ROLES
from scripts.rehearse_restore import main as rehearse_restore


def validate_limits(env):
    # Compose requires credentials even when only rendering. Never render them to a log.
    settings = {**env, **{key: secrets.token_urlsafe(32) for key in ROLES}}
    command = ["docker", "compose", "-f", str(ROOT / "compose.yaml"), "--profile", "cpu",
               "--profile", "gpu", "config", "--format", "json"]
    for overrides, expected in [
        ({}, (4.0, 8 * 1024**3, 256)),
        ({"OLLAMA_CPU_LIMIT": "2.5", "OLLAMA_MEMORY_LIMIT": "6g", "OLLAMA_PIDS_LIMIT": "160"},
         (2.5, 6 * 1024**3, 160)),
    ]:
        result = subprocess.run(command, env={**settings, **overrides}, check=True, capture_output=True)
        services = json.loads(result.stdout)["services"]
        for service in ("ollama-cpu", "ollama-gpu"):
            spec = services[service]
            actual = (float(spec["cpus"]), int(spec["mem_limit"]), int(spec["pids_limit"]))
            if actual != expected:
                raise ValueError(f"{service} CPU, memory or PID limits differ from the expected values")
    print("Verified default and overridden Compose limits for both model profiles", flush=True)


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    keep = {"PATH", "HOME", "LANG", "XDG_RUNTIME_DIR", "DOCKER_CONFIG", "TMPDIR",
            "http_proxy", "https_proxy", "no_proxy", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY"}
    env = {key: value for key, value in os.environ.items() if key in keep}
    env["COMPOSE_DISABLE_ENV_FILE"] = "1"
    if not shutil.which("docker"):
        print("BLOCKED: Docker CLI unavailable", file=sys.stderr)
        return 2
    for socket in ("/var/run/docker.sock", "/run/codex-docker/docker.sock", f"/run/user/{os.getuid()}/docker.sock"):
        env["DOCKER_HOST"] = "unix://" + socket
        try:
            info = subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"], env=env,
                                  capture_output=True, timeout=20)
        except subprocess.TimeoutExpired:
            continue
        if info.returncode == 0:
            break
    else:
        print("BLOCKED: local Docker daemon unavailable", file=sys.stderr)
        return 2
    compose = subprocess.run(["docker", "compose", "version", "--short"], env=env, capture_output=True)
    if compose.returncode:
        print("BLOCKED: Docker Compose plugin unavailable", file=sys.stderr)
        return 2

    print("RELAY_CONTAINER_STAGE compose_limits", flush=True)
    validate_limits(env)
    with TemporaryDirectory(prefix="relay-container-validation-") as work:
        iid = Path(work) / "app-image"
        env["BUILDX_CONFIG"] = str(Path(work) / "buildx")
        command = ["docker", "build", "--iidfile", str(iid), "-f", "infrastructure/Dockerfile"]
        ca = Path("/etc/ssl/certs/ca-certificates.crt")
        if ca.is_file():
            command.extend(["--secret", f"id=build_ca,src={ca}"])
        print("RELAY_CONTAINER_STAGE image_build", flush=True)
        subprocess.run([*command, "."], cwd=ROOT, env=env, check=True)
        image = iid.read_text().strip()
        print("RELAY_CONTAINER_STAGE persistence_restore", flush=True)
        rehearse_restore(["--run", "--image", image], validation_env=env)
        engine_version = info.stdout.decode("ascii").strip().removeprefix("v")
        compose_version = compose.stdout.decode("ascii").strip().removeprefix("v")
        print(f"RELAY_CONTAINER_RUNTIME {engine_version} {compose_version} {image}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
