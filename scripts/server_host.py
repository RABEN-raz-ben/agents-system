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
            or ports[0].get("target") != 8780 or ports[0].get("protocol", "tcp") != "tcp"
            or not re.fullmatch(r"0|[1-9][0-9]{0,4}", str(ports[0].get("published", "")))
            or int(ports[0]["published"]) > 65535):
        raise ValueError("The console must have exactly one IPv4 loopback binding to port 8780")
    env = app["environment"]
    if env.get("MODEL_EXTERNAL_KEY"):
        raise ValueError("Keep owner external credentials outside the server containers")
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
    if set(services) != ({"app", runtime} if runtime else {"app"}):
        raise ValueError("Unexpected service in the selected managed profile")
    if runtime:
        service = services[runtime]
        if any(service.get("environment", {}).get(key) for key in (*config.ROLES, "MODEL_EXTERNAL_KEY")):
            raise ValueError("Keep application credentials outside the inference runtime")
        if profile in {"cpu", "gpu"}:
            validate_ollama_limits(service.get("environment", {}))
        networks = service.get("networks", {})
        if (service.get("ports") or service.get("network_mode") or not networks
                or any(not manifest["networks"][net].get("internal") for net in networks)):
            raise ValueError("Model runtime requires private internal networks and zero published ports")


def _container_status(raw, runtime, port):
    # Compose v2 can emit a JSON array or one object per line. Its other fields may
    # contain commands, image/registry addresses, labels and host or project names.
    rows = [] if not raw.strip() else (json.loads(raw) if raw.lstrip().startswith("[")
                                        else [json.loads(line) for line in raw.splitlines() if line.strip()])
    expected = {"app", runtime} if runtime else {"app"}
    states = {}
    unexpected = 0
    bad_publish = False
    app_ports = []
    for row in rows:
        service = row.get("Service")
        state = row.get("State")
        if state not in {"created", "running", "paused", "restarting", "removing", "exited", "dead"}:
            state = "unknown"
        health = row.get("Health")
        if health not in {"healthy", "unhealthy", "starting"}:
            health = "unreported"
        if service in expected:
            states.setdefault(service, []).append({"state": state, "health": health})
        if state in {"created", "dead", "exited"}:
            continue
        if service not in expected:
            unexpected += 1
        for mapping in row.get("Publishers") or []:
            if not mapping.get("PublishedPort"):
                continue
            published = mapping["PublishedPort"]
            valid = (service == "app" and mapping.get("URL") == "127.0.0.1" and mapping.get("TargetPort") == 8780
                     and type(published) is int and 1 <= published <= 65535 and port in (0, published)
                     and mapping.get("Protocol") == "tcp")
            if valid:
                app_ports.append(published)
            else:
                bad_publish = True
    services = {name: states.get(name, []) for name in sorted(expected)}
    healthy = all(len(rows) == 1 and rows[0] == {"state": "running", "health": "healthy"} for rows in services.values())
    app_binding = len(app_ports) == 1
    return {"services": services, "unexpected_active_containers": unexpected, "expected_app_binding": app_binding,
            "observed_loopback_port": app_ports[0] if app_binding else None, "unexpected_binding": bad_publish,
            "ready": healthy and app_binding and not bad_publish and not unexpected}


def lifecycle(action, profile=None, root=config.ROOT, run=subprocess.run):
    path = root / ".env"
    if action == "prepare":
        config.initialize(root)
    settings = config.read_env(path)
    if profile is None:
        profile = settings.get("RELAY_PROFILE") or "mock"
    # Shutdown selects the existing project across all profiles, even when the next boot is misconfigured.
    updates = routing(profile) if action != "stop" else {}
    project = settings.get("COMPOSE_PROJECT_NAME") or "relay-workbench"
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", project):
        raise ValueError("Invalid COMPOSE_PROJECT_NAME")
    command = [DOCKER, "compose", "-f", str(root / "compose.yaml"), "--env-file", str(path),
               "-p", project]
    # Only the reviewed manifest and private file configure the boot service.
    env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/root",
           "COMPOSE_DISABLE_ENV_FILE": "true"}
    if profile == "vllm" and action in {"prepare", "start"}:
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
                     stderr=subprocess.PIPE if action == "status" else None,
                     stdout=subprocess.PIPE if capture else None, text=True)
        return result.stdout

    if action == "stop":
        compose("--profile", "*", "stop", "--timeout", "40")
        return
    selected = ["--profile", profile] if profile != "mock" else []
    manifest = json.loads(compose(*selected, "config", "--format", "json", capture=True))
    validate_manifest(manifest, profile)
    runtime = SERVICES[profile]
    if action == "status":
        port = int(manifest["services"]["app"]["ports"][0]["published"])
        containers = compose("--profile", "*", "ps", "--all", "--format", "json", capture=True)
        return {"project": project, "profile": profile, "configured_loopback_port": port,
                **_container_status(containers, runtime, port)}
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
    parser.add_argument("action", choices=["prepare", "start", "stop", "status"])
    parser.add_argument("--profile", choices=SERVICES)
    args = parser.parse_args()
    if args.profile and args.action != "prepare":
        parser.error("--profile is set during preparation")
    try:
        result = lifecycle(args.action, args.profile)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        raise SystemExit(str(exc)) from None
    if args.action == "status":
        print(json.dumps(result, sort_keys=True))
        if not result["ready"]:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
