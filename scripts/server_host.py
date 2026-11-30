"""Manage the single Compose deployment started by the Relay systemd unit."""

import argparse
import json
import re
import subprocess

from scripts import config
from scripts.model_admin import snapshot, validate_ollama_limits
from scripts.server_profile import SERVICES, routing

DOCKER = "/usr/bin/docker"


def validate_manifest(manifest, profile):
    """Inspect the effective Compose configuration without logging role tokens."""
    services = manifest["services"]
    app = services["app"]
    ports = app.get("ports", [])
    if (app.get("network_mode") or len(ports) != 1 or ports[0].get("host_ip") != "127.0.0.1"
            or ports[0].get("target") != 8780):
        raise ValueError("The console must have exactly one IPv4 loopback binding to port 8780")
    env = app["environment"]
    expected = routing(profile)
    if (env.get("MODEL_PROVIDER") != expected["MODEL_PROVIDER"]
            or env.get("MODEL_LOCAL_SERVICE") != expected["COMPOSE_MODEL_SERVICE"]
            or env.get("MODEL_LOCAL_URL") != expected["COMPOSE_MODEL_URL"]):
        raise ValueError("Provider settings disagree with RELAY_PROFILE; rerun installer with --profile")
    routes = json.loads(env.get("MODEL_ROUTES") or "{}")
    if not isinstance(routes, dict) or any(v not in {"mock", "local"} for v in routes.values()):
        raise ValueError("Server agent routes must use private providers")
    if env.get("MODEL_FALLBACK") not in {None, "", "local", "mock"}:
        raise ValueError("Server fallback must use a private provider")
    runtime = SERVICES[profile]
    if runtime:
        service = services[runtime]
        if profile in {"cpu", "gpu"}:
            validate_ollama_limits(service.get("environment", {}))
        networks = service.get("networks", {})
        if (service.get("ports") or service.get("network_mode") or not networks
                or any(not manifest["networks"][net].get("internal") for net in networks)):
            raise ValueError("Model runtime requires private internal networks and zero published ports")


def lifecycle(action, profile=None, root=config.ROOT, run=subprocess.run):
    path = root / ".env"
    if action == "prepare":
        config.initialize(root)
    settings = config.read_env(path)
    if profile is None:
        profile = settings.get("RELAY_PROFILE") or "mock"
    updates = routing(profile)
    project = settings.get("COMPOSE_PROJECT_NAME") or "relay-workbench"
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", project):
        raise ValueError("Invalid COMPOSE_PROJECT_NAME")
    command = [DOCKER, "compose", "-f", str(root / "compose.yaml"), "--env-file", str(path),
               "-p", project]
    # Only the reviewed manifest and private file configure the boot service.
    env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/root",
           "COMPOSE_DISABLE_ENV_FILE": "true"}
    if profile == "vllm" and action != "stop":
        if not settings.get("VLLM_MODEL_DIR"):
            raise ValueError("Stage the safetensors directory with scripts.model_admin before starting vLLM")
        snapshot(settings["VLLM_MODEL_DIR"])
    if action == "prepare":
        env.update(updates)
        if profile in {"gpu", "vllm"}:
            detected = run(["/usr/bin/nvidia-smi", "--query-gpu=uuid", "--format=csv,noheader"],
                           check=True, capture_output=True, text=True).stdout
            if not detected.strip().startswith("GPU-"):
                raise ValueError("No working NVIDIA GPU. Check nvidia-smi and --nvidia")
            runtimes = run([DOCKER, "info", "--format", "{{json .Runtimes}}"], check=True,
                           capture_output=True, text=True, env=env).stdout
            if "nvidia" not in json.loads(runtimes):
                raise ValueError("Configure the NVIDIA Container Toolkit using --nvidia")

    def compose(*args, capture=False):
        result = run([*command, *args], check=True, cwd=root, env=env,
                     stdout=subprocess.PIPE if capture else None, text=True)
        return result.stdout

    if action == "stop":
        compose("--profile", "*", "stop", "--timeout", "40")
        return
    selected = ["--profile", profile] if profile != "mock" else []
    manifest = json.loads(compose(*selected, "config", "--format", "json", capture=True))
    validate_manifest(manifest, profile)
    runtime = SERVICES[profile]
    if action == "prepare":
        compose(*selected, "build", "app")
        if runtime:
            compose(*selected, "pull", runtime)
        config.update_env(path, updates)
        return
    existing = compose("--profile", "*", "ps", "--all", "--services", capture=True)
    conflicts = sorted(set(existing.splitlines()) & (set(SERVICES.values()) - {runtime, None}))
    if conflicts:
        compose("--profile", "*", "stop", "--timeout", "40", *conflicts)
    compose(*selected, "up", "--no-build", "--pull", "never", "-d", "--wait",
            "--wait-timeout", "750", "app", *([runtime] if runtime else []))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "start", "stop"])
    parser.add_argument("--profile", choices=SERVICES)
    args = parser.parse_args()
    if args.profile and args.action != "prepare":
        parser.error("--profile is set during preparation")
    try:
        lifecycle(args.action, args.profile)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()
