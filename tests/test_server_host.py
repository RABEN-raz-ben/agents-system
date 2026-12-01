import copy
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from scripts import config, server_host as host


def manifest(profile):
    route = host.routing(profile)
    app = {
        "ports": [{"host_ip": "127.0.0.1", "target": 8780, "published": "18780", "protocol": "tcp"}],
        "environment": {
            "MODEL_PROVIDER": route["MODEL_PROVIDER"],
            "MODEL_LOCAL_URL": route["COMPOSE_MODEL_URL"],
            "MODEL_LOCAL_SERVICE": route["COMPOSE_MODEL_SERVICE"],
        },
    }
    services = {"app": app}
    if host.SERVICES[profile]:
        services[host.SERVICES[profile]] = {"networks": {"private": {}}}
    if profile in {"cpu", "gpu"}:
        services[host.SERVICES[profile]]["environment"] = {
            "OLLAMA_MAX_LOADED_MODELS": "1", "OLLAMA_NUM_PARALLEL": "1",
            "OLLAMA_CONTEXT_LENGTH": "4096", "OLLAMA_MAX_QUEUE": "16",
        }
    return {"services": services, "networks": {"private": {"internal": True}}}


class HostTests(unittest.TestCase):
    def test_plan_runs_offline_without_commands_or_environment(self):
        script = config.ROOT / "scripts/server-install"
        for profile in host.SERVICES:
            result = subprocess.run([script, "--nvidia", "--tailscale", "--profile", profile],
                                    env={"PATH": "/does-not-exist"}, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0)
            self.assertIn("Plan only", result.stdout)
            self.assertIn(f"Compose profile: {profile}", result.stdout)
        for args in (["--profile"], ["--profile", "external"], ["--apply", "--dry-run"]):
            result = subprocess.run([script, *args], capture_output=True)
            self.assertNotEqual(result.returncode, 0)

    def test_private_ingress_and_routes(self):
        base = manifest("gpu")
        for section, key, value in [
            ("app", "ports", []),
            ("app", "ports", [{"host_ip": "0.0.0.0", "target": 8780}]),
            ("ollama-gpu", "ports", ["11434:11434"]),
            ("ollama-gpu", "network_mode", "host"),
            ("ollama-gpu", "networks", {}),
        ]:
            model = copy.deepcopy(base)
            model["services"][section][key] = value
            with self.assertRaises(ValueError):
                host.validate_manifest(model, "gpu")
        for key, value in [("MODEL_PROVIDER", "mock"), ("MODEL_FALLBACK", "external"),
                           ("MODEL_ROUTES", '{"writer":"external"}'),
                           ("MODEL_LOCAL_URL", "https://example.com/v1"), ("MODEL_EXTERNAL_KEY", "fixture")]:
            model = copy.deepcopy(base)
            model["services"]["app"]["environment"][key] = value
            with self.assertRaises(ValueError):
                host.validate_manifest(model, "gpu")
        for key in config.ROLES:
            model = copy.deepcopy(base)
            model["services"]["ollama-gpu"]["environment"][key] = "synthetic-role"
            with self.assertRaisesRegex(ValueError, "credentials"):
                host.validate_manifest(model, "gpu")
        extra = copy.deepcopy(base)
        extra["services"]["custom"] = {"ports": ["9000:9000"]}
        with self.assertRaisesRegex(ValueError, "Unexpected service"):
            host.validate_manifest(extra, "gpu")
        for field, value in (("published", "8780-8790"), ("published", "65536"), ("protocol", "udp")):
            model = copy.deepcopy(base)
            model["services"]["app"]["ports"][0][field] = value
            with self.assertRaisesRegex(ValueError, "loopback"):
                host.validate_manifest(model, "gpu")
        base["networks"]["private"]["internal"] = False
        with self.assertRaises(ValueError):
            host.validate_manifest(base, "gpu")

    def test_status_checks_deployed_state_and_never_echoes_container_metadata(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shutil.copyfile(config.ROOT / ".env.example", root / ".env.example")
            config.initialize(root)
            config.update_env(root / ".env", {"COMPOSE_PROJECT_NAME": "relay-trial", **host.routing("cpu")})
            raw_port = {"URL": "127.0.0.1", "TargetPort": 8780, "PublishedPort": 18780, "Protocol": "tcp"}
            app = {"Service": "app", "Health": "healthy", "State": "running", "Publishers": [raw_port],
                   "Command": "private-argument", "Labels": "private-label"}
            model = {"Service": "ollama-cpu", "Health": "healthy", "State": "running", "Publishers": None}
            def status(rows, *, array=False, port="18780"):
                def run(args, **kwargs):
                    self.assertIn("relay-trial", args)
                    if "config" in args:
                        spec = manifest("cpu")
                        spec["services"]["app"]["ports"][0]["published"] = port
                        output = json.dumps(spec)
                    else:
                        self.assertEqual(args[-6:], ["--profile", "*", "ps", "--all", "--format", "json"])
                        output = json.dumps(rows) if array else "\n".join(json.dumps(r) for r in rows)
                    return subprocess.CompletedProcess(args, 0, output)
                return host.lifecycle("status", root=root, run=run)

            for array in (True, False):
                result = status([app, model], array=array)
                self.assertTrue(result["ready"])
                self.assertEqual(result["configured_loopback_port"], 18780)
                self.assertNotIn("private-", json.dumps(result))
            self.assertEqual(status([app, model], port="0")["observed_loopback_port"], 18780)
            for rows in ([], [app], [app, model, model], [dict(app, Health="unhealthy"), model],
                         [dict(app, Publishers=[]), model], [app, model, dict(model, Service="private-orphan")],
                         [app, dict(model, Publishers=[dict(raw_port, URL="0.0.0.0")])]):
                with self.subTest(count=len(rows)):
                    result = status(rows)
                    self.assertFalse(result["ready"])
                    self.assertNotIn("private-", json.dumps(result))

    def test_restart_reuses_project_and_stops_only_conflicting_runtime(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shutil.copyfile(config.ROOT / ".env.example", root / ".env.example")
            config.initialize(root)
            config.update_env(root / ".env", {"COMPOSE_PROJECT_NAME": "relay-restored", **host.routing("cpu")})
            calls = []

            def run(args, **kwargs):
                calls.append(args)
                output = json.dumps(manifest("cpu")) if "config" in args else "app\nollama-gpu\n"
                return subprocess.CompletedProcess(args, 0, output)

            host.lifecycle("start", root=root, run=run)
            self.assertEqual(calls[-2][-4:], ["stop", "--timeout", "40", "ollama-gpu"])
            self.assertEqual(calls[-1][-2:], ["app", "ollama-cpu"])
            self.assertIn("never", calls[-1])
            self.assertIn("--no-build", calls[-1])
            for args in calls:
                self.assertIn("relay-restored", args)
                self.assertNotIn("down", args)
                self.assertNotIn("--volumes", args)
            host.lifecycle("stop", root=root, run=run)
            self.assertEqual(calls[-1][-3:], ["stop", "--timeout", "40"])

            # A typo during maintenance must not leave the old project running.
            config.update_env(root / ".env", {"RELAY_PROFILE": "misspelled"})
            calls.clear()
            with self.assertRaisesRegex(ValueError, "Invalid RELAY_PROFILE"):
                host.lifecycle("start", root=root, run=run)
            self.assertFalse(calls)
            host.lifecycle("stop", root=root, run=run)
            self.assertEqual(len(calls), 1)
            self.assertIn("relay-restored", calls[0])
            self.assertEqual(calls[0][-5:], ["--profile", "*", "stop", "--timeout", "40"])

    def test_invalid_effective_queue_blocks_preparation_and_boot_before_mutation(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shutil.copyfile(config.ROOT / ".env.example", root / ".env.example")
            config.initialize(root)
            broken = manifest("cpu")
            broken["services"]["ollama-cpu"]["environment"]["OLLAMA_MAX_QUEUE"] = "-1"
            for action in ("prepare", "start"):
                def run(args, **kwargs):
                    self.assertIn("config", args)
                    return subprocess.CompletedProcess(args, 0, json.dumps(broken))
                with self.assertRaisesRegex(ValueError, "OLLAMA_MAX_QUEUE"):
                    host.lifecycle(action, "cpu", root=root, run=run)

    def test_failed_runtime_pull_preserves_working_configuration(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shutil.copyfile(config.ROOT / ".env.example", root / ".env.example")
            config.initialize(root)
            before = (root / ".env").read_bytes()

            def run(args, **kwargs):
                if "pull" in args:
                    raise subprocess.CalledProcessError(1, args)
                return subprocess.CompletedProcess(args, 0, json.dumps(manifest("cpu")))

            with self.assertRaises(subprocess.CalledProcessError):
                host.lifecycle("prepare", "cpu", root=root, run=run)
            self.assertEqual((root / ".env").read_bytes(), before)
