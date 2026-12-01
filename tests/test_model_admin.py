import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import config
from scripts.model_admin import IMPORT_GGUF, PULL_MODEL, Runtime, model_name, snapshot, validate_ollama_limits


class ModelAdminTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.env = self.root / ".env"
        (self.root / ".env.example").write_text("# keep\nMODEL_PROVIDER=mock\n")
        config.initialize(self.root)
        self.runtime = Runtime(self.env)
        local = patch.object(self.runtime, "require_local_engine")
        self.local = local.start()
        self.addCleanup(local.stop)

    def snapshot(self):
        path = self.root / "snapshot"
        path.mkdir()
        for name, data in {
            "config.json": "{}", "tokenizer_config.json": '{"chat_template":"{{ messages }}"}',
            "tokenizer.json": "{}", "model.safetensors": "test fixture",
        }.items():
            (path / name).write_text(data)
        return path

    def test_exact_names_exclude_external_registries_cloud_and_arguments(self):
        for name in ("qwen2.5:7b", "qwen2.5-coder:7b", "gemma3:4b-it-q4_K_M"):
            self.assertEqual(model_name(name, "cpu"), name)
        for name in ("qwen2.5", "foo:cloud", "qwen:7b-cloud", "evil.net/foo:tag",
                     "--escape", "https://localhost:1", "foo:tag\nNEXT=value"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                model_name(name, "gpu")
        self.assertEqual(model_name("Qwen/Local-7B", "vllm"), "Qwen/Local-7B")

    def test_download_consent_and_idle_weights_checked_before_mutation(self):
        with patch.object(self.runtime, "run") as run:
            with self.assertRaisesRegex(ValueError, "confirm-download"):
                self.runtime.download("qwen2.5:7b", False)
            run.assert_not_called()
        with patch.object(self.runtime, "output", return_value="ollama-gpu\n"), patch.object(self.runtime, "run") as run:
            with self.assertRaisesRegex(ValueError, "stop"):
                self.runtime.download("qwen2.5:7b", True)
            run.assert_not_called()

    def test_downloader_sees_only_weight_volume_and_no_application_credentials(self):
        manifest = {"services": {"ollama-cpu": {"image": "pinned-image"}},
                    "volumes": {"weights": {"name": "test_weights"}}}
        with patch.object(self.runtime, "output", side_effect=["app\n", json.dumps(manifest)]), \
                patch.object(self.runtime, "run") as run:
            self.runtime.download("qwen2.5:7b", True)
        create, download = [c.args[0] for c in run.call_args_list]
        self.assertIn("--no-recreate", create)
        self.assertEqual(download[:5], ["docker", "run", "--rm", "--pull", "never"])
        self.assertEqual([download[i+1] for i, item in enumerate(download) if item == "-v"],
                         ["test_weights:/root/.ollama"])
        self.assertEqual(download[-1], "qwen2.5:7b")
        self.assertNotIn("--env-file", download)
        self.assertNotIn("-p", download)

    def test_switch_checks_all_local_inventory_and_retains_existing_keys(self):
        args = argparse.Namespace(profile="gpu", model="qwen2.5:7b",
                                  role=["software_engineer=qwen2.5-coder:7b"])
        before = self.env.read_bytes()
        with patch.object(self.runtime, "inventory", return_value=[args.model]):
            with self.assertRaisesRegex(ValueError, "unavailable"):
                self.runtime.switch(args)
        self.assertEqual(before, self.env.read_bytes())
        with patch.object(self.runtime, "inventory", return_value=[args.model, "qwen2.5-coder:7b"]):
            self.runtime.switch(args)
        new = config.read_env(self.env)
        self.assertEqual(new["RELAY_PROFILE"], "gpu")
        self.assertEqual(new["COMPOSE_MODEL_SERVICE"], "ollama")
        self.assertEqual(new["MODEL_LOCAL_MODELS"], '{"software_engineer":"qwen2.5-coder:7b"}')
        self.assertEqual(new["ADMIN_TOKEN"], self.runtime.settings["ADMIN_TOKEN"])
        self.assertEqual(self.env.stat().st_mode & 0o777, 0o600)
        self.assertTrue(self.env.read_text().startswith("# keep\n"))

    def test_vllm_stage_and_switch_are_offline_and_refuse_unsafe_shards(self):
        path = self.snapshot()
        args = argparse.Namespace(profile="vllm", model=None, sha256=None, source=path)
        with patch.object(self.runtime, "run") as run:
            self.runtime.stage(args)
            run.assert_not_called()
        runtime = Runtime(self.env)
        runtime.switch(argparse.Namespace(profile="vllm", model="local-chat", role=[]))
        self.assertEqual(config.read_env(self.env)["COMPOSE_MODEL_URL"], "http://vllm:8000/v1")
        (path / "model.safetensors.index.json").write_text('{"weight_map":{"a":"../secret.safetensors"}}')
        with self.assertRaisesRegex(ValueError, "shard"):
            snapshot(path)

    def test_snapshot_refuses_auto_code_missing_template_links_private_files_and_pickle(self):
        path = self.snapshot()
        for name in ("model.bin", "model.py", ".env", "model.pkl"):
            item = path / name
            item.touch()
            with self.assertRaisesRegex(ValueError, "unexpected"):
                snapshot(path)
            item.unlink()
        link = path / "LICENSE"
        link.symlink_to(self.env)
        with self.assertRaisesRegex(ValueError, "links"):
            snapshot(path)
        link.unlink()
        (path / "config.json").write_text('{"auto_map":{"AutoConfig":"custom.Custom"}}')
        with self.assertRaisesRegex(ValueError, "standard configurations"):
            snapshot(path)
        (path / "config.json").write_text("{}")
        (path / "tokenizer_config.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "chat template"):
            snapshot(path)

    def test_offline_gguf_staging_checks_magic_source_digest_and_tag(self):
        path = self.root / "weights.gguf"
        path.write_bytes(b"bogus")
        args = argparse.Namespace(profile="cpu", model="local:fixture", sha256="0"*64, source=path)
        with patch.object(self.runtime, "run") as run:
            with self.assertRaisesRegex(ValueError, "GGUF"):
                self.runtime.stage(args)
            path.write_bytes(b"GGUF fixture")
            args.sha256 = "bad"
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                self.runtime.stage(args)
            run.assert_not_called()
            args.sha256 = "a"*64
            self.runtime.stage(args)
            cmd = run.call_args.args[0]
            self.assertEqual(cmd[-3:], ["stage", "local:fixture", args.sha256])
            self.assertLess(cmd[-4].index("sha256sum -c"), cmd[-4].index("ollama create"))

    @unittest.skipUnless(shutil.which("sha256sum"), "Linux checksum utility unavailable")
    def test_gguf_import_executes_create_only_after_transferred_bytes_match(self):
        # Run the actual container-side command with a small fake GGUF and a recording CLI.
        log = self.root / "created"
        cli = self.root / "ollama"
        cli.write_text('#!/bin/sh\nset -eu\n[ "$1" != list ] || exit 0\ntest "$(cat Modelfile)" = "FROM ./model.gguf"\n'
                       'printf "%s\\n" "$@" > "$RECORDED"\n')
        cli.chmod(0o700)
        data = b"GGUF fixture"
        env = dict(os.environ, PATH=str(self.root) + ":" + os.environ["PATH"],
                   TMPDIR=str(self.root), RECORDED=str(log))
        cmd = ["sh", "-ec", IMPORT_GGUF, "stage", "local:fixture"]
        bad = subprocess.run([*cmd, "a"*64], input=data, env=env, capture_output=True)
        self.assertNotEqual(bad.returncode, 0)
        self.assertFalse(log.exists())
        subprocess.run([*cmd, hashlib.sha256(data).hexdigest()], check=True,
                       input=data, env=env, capture_output=True)
        self.assertEqual(log.read_text().splitlines(), ["create", "local:fixture", "-f", "Modelfile"])

    def test_existing_operator_tag_blocks_download_and_import_before_weight_changes(self):
        cli = self.root / "ollama"
        cli.write_text('#!/bin/sh\ncase "$1" in\n'
                       'list) printf "NAME ID SIZE\nqwen2.5:7b original 4GB\n";;\n'
                       'serve) exec sleep 60;;\n'
                       '*) touch "$RECORDED";;\nesac\n')
        cli.chmod(0o700)
        log = self.root / "weight-mutation"
        env = dict(os.environ, PATH=str(self.root) + ":" + os.environ["PATH"], RECORDED=str(log))
        for operation in (IMPORT_GGUF, PULL_MODEL):
            result = subprocess.run(["sh", "-ec", operation, "test", "qwen2.5:7b", "a"*64],
                                    input=b"GGUF fixture", env=env, capture_output=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"already exists", result.stderr)
            self.assertFalse(log.exists())

    def test_scheduler_requires_finite_positive_limits(self):
        limits = dict.fromkeys(("OLLAMA_MAX_LOADED_MODELS", "OLLAMA_NUM_PARALLEL",
                                "OLLAMA_CONTEXT_LENGTH", "OLLAMA_MAX_QUEUE"), "2")
        validate_ollama_limits(limits)
        for key in limits:
            for value in ("0", "-1", "all", "unlimited", "1.5", "", "2147483648"):
                with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, key):
                    validate_ollama_limits({**limits, key: value})

    def test_remote_docker_context_refused(self):
        runtime = Runtime(self.env)
        with patch.object(runtime, "run", return_value=argparse.Namespace(stdout="ssh://remote.example\n")):
            with self.assertRaisesRegex(ValueError, "Unix-socket"):
                runtime.inventory("cpu")

    @unittest.skipUnless(shutil.which("docker"), "Docker Compose CLI unavailable")
    def test_compose_renders_private_profiles_parallelism_and_runtime_limits(self):
        if subprocess.run(["docker", "compose", "version"], capture_output=True).returncode:
            self.skipTest("Compose CLI unavailable")
        config.update_env(self.env, {"OLLAMA_MAX_LOADED_MODELS":"2", "OLLAMA_NUM_PARALLEL":"3",
                                     "VLLM_MAX_NUM_SEQS":"4", "VLLM_TENSOR_PARALLEL_SIZE":"2"})
        manifest = json.loads(self.runtime.output("--profile", "*", "config", "--format", "json"))
        for name in ("ollama-cpu","ollama-gpu","vllm"):
            service = manifest["services"][name]
            self.assertFalse(service.get("ports"))
            self.assertEqual(set(service["networks"]), {"private"})
            self.assertTrue(manifest["networks"]["private"]["internal"])
            self.assertTrue(service["healthcheck"]["test"])
            self.assertRegex(service["image"], r"@sha256:[0-9a-f]{64}$")
            self.assertGreater(int(service["mem_limit"]), 0)
        env = manifest["services"]["ollama-gpu"]["environment"]
        self.assertEqual((env["OLLAMA_MAX_LOADED_MODELS"], env["OLLAMA_NUM_PARALLEL"]), ("2","3"))
        engine = manifest["services"]["vllm"]
        weights, = engine["volumes"]
        self.assertEqual((weights["type"], weights["target"], weights["read_only"]), ("bind", "/weights", True))
        # Normalization can omit bind options. Also check the declared policy below.
        self.assertIs(weights["bind"].get("create_host_path", False), False)
        # Positive control: the explicit policy must govern this particular mount.
        # Deleting the declaration or changing it to true must break this check.
        source = (config.ROOT / "compose.yaml").read_text()
        control = self.root / "control.yaml"
        control.write_text(source.replace("create_host_path: false", "create_host_path: true"))
        raw_options = ["--no-interpolate", "--no-normalize", "--format", "json"]
        declared = json.loads(self.runtime.output("--profile", "*", "config", *raw_options))
        declared_weights, = declared["services"]["vllm"]["volumes"]
        self.assertIs(declared_weights["bind"].get("create_host_path", False), False)
        rendered = self.runtime.run(["docker", "compose", "-f", str(control), "--env-file", str(self.env),
                                     "--profile", "*", "config", *raw_options],
                                    stdout=subprocess.PIPE, text=True)
        control_weights, = json.loads(rendered.stdout)["services"]["vllm"]["volumes"]
        self.assertIs(control_weights["bind"]["create_host_path"], True)
        self.assertEqual(engine["deploy"]["resources"]["reservations"]["devices"][0]["count"], 2)
        self.assertEqual(engine["command"][engine["command"].index("--max-num-seqs")+1], "4")
