"""Owner CLI for staging, selecting and inspecting private Compose models."""

import argparse
import json
import os
from pathlib import Path
import re
import stat
import subprocess

from scripts import config
from scripts.server_profile import SERVICES, routing


PROFILES = ("cpu", "gpu", "vllm")
TAG = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}(?:\.[a-z0-9_-]+)*:[A-Za-z0-9][A-Za-z0-9._-]{0,95}")
SERVED_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}(?:/[A-Za-z0-9][A-Za-z0-9._-]{0,95})?")
CLOUD = re.compile(r"(?:^|[-._:/])cloud(?:$|[-._:/])", re.I)
WEIGHTS_LOCK = "/root/.ollama/.relay-model-admin.lock"

# Both writers acquire the same kernel lock in the weights volume. Fail closed
# if the serving process cannot list its inventory.
CHECK_NEW_TAG = """
inventory=$(ollama list)
if ! printf '%s\n' "$inventory" | awk -v tag="$1" 'tolower($1) == tolower(tag) { exit 1 }'; then
  echo 'The model tag already exists. Keep the existing version and use a new tag.' >&2
  exit 1
fi
"""

# Only positional parameters carry operator values. The GGUF enters through stdin.
IMPORT_GGUF = "set -eu\n" + CHECK_NEW_TAG + """
umask 077
dir=$(mktemp -d)
trap 'rm -rf "$dir"' EXIT
cd "$dir"
cat > model.gguf
printf '%s  model.gguf\n' "$2" | sha256sum -c -
printf 'FROM ./model.gguf\n' > Modelfile
ollama create "$1" -f Modelfile
"""

PULL_MODEL = """
set -eu
ollama serve >/dev/null 2>&1 &
server=$!
trap 'kill "$server" 2>/dev/null || true' EXIT
i=0
until ollama list >/dev/null 2>&1; do
  i=$((i + 1))
  [ "$i" -lt 30 ] && kill -0 "$server" || exit 1
  sleep 1
done
""" + CHECK_NEW_TAG + """
timeout 2h ollama pull "$1"
"""


def validate_ollama_limits(environment):
    for key in ("OLLAMA_MAX_LOADED_MODELS", "OLLAMA_NUM_PARALLEL",
                "OLLAMA_CONTEXT_LENGTH", "OLLAMA_MAX_QUEUE"):
        value = str(environment.get(key, ""))
        if not re.fullmatch(r"[1-9][0-9]{0,9}", value) or int(value) > 2**31 - 1:
            raise ValueError(f"{key} must be a positive 32-bit integer")


def model_name(value, profile):
    pattern = SERVED_ID if profile == "vllm" else TAG
    if not isinstance(value, str) or len(value) > 200 or not pattern.fullmatch(value) or CLOUD.search(value):
        raise ValueError("Use a local served ID or an official Ollama library name with explicit tag")
    return value


def snapshot(source):
    """Accept a dedicated, flat, materialized Transformers chat snapshot."""
    path = Path(source).absolute()
    if path != path.resolve(strict=True) or not path.is_dir():
        raise ValueError("Use a materialized model directory with no symbolic links")
    if re.search(r"[\x00-\x1f\x7f$\"'\\#]", str(path)):
        raise ValueError("Snapshot path contains unsupported configuration characters")
    allowed = re.compile(r"(?:[A-Za-z0-9_.-]+\.safetensors|model\.safetensors\.index\.json|"
                         r"(?:config|generation_config|tokenizer|tokenizer_config|vocab|added_tokens|"
                         r"special_tokens_map)\.json|merges\.txt|tokenizer\.model|chat_template\.jinja|"
                         r"LICENSE(?:\.txt)?|README\.md|NOTICE)")
    files = set()
    for entry in path.iterdir():
        info = entry.lstat()
        if (not allowed.fullmatch(entry.name) or not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1 or len(files) >= 2048):
            raise ValueError("Snapshot contains unexpected files or links")
        files.add(entry.name)
    if not {"config.json", "tokenizer_config.json"} <= files or not files & {"tokenizer.json", "tokenizer.model"}:
        raise ValueError("Snapshot is missing its model or tokenizer configuration")

    def metadata(name):
        if (path / name).stat().st_size > 16 * 1024 * 1024:
            raise ValueError("Snapshot metadata exceeds 16 MiB")
        value = json.loads((path / name).read_bytes())
        if not isinstance(value, dict) or value.get("auto_map"):
            raise ValueError("Use standard configurations supported by the pinned runtime")
        return value

    metadata("config.json")
    tokenizer = metadata("tokenizer_config.json")
    if not tokenizer.get("chat_template") and "chat_template.jinja" not in files:
        raise ValueError("The staged model needs a chat template")
    if "model.safetensors.index.json" in files:
        mapping = metadata("model.safetensors.index.json").get("weight_map")
        if not isinstance(mapping, dict) or not mapping:
            raise ValueError("Invalid safetensors shard index")
        if any(not isinstance(f, str) or not f.endswith(".safetensors") or f not in files
               for f in mapping.values()):
            raise ValueError("Incomplete or invalid safetensors shard list")
    elif "model.safetensors" not in files:
        raise ValueError("Snapshot needs model.safetensors or a complete indexed shard set")
    return str(path)


class Runtime:
    def __init__(self, path):
        self.path = Path(path).absolute()
        self.settings = config.read_env(self.path)
        project = self.settings.get("COMPOSE_PROJECT_NAME") or "relay-workbench"
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", project):
            raise ValueError("Invalid Compose project name")
        self.compose = ["docker", "compose", "-f", str(config.ROOT / "compose.yaml"),
                        "--env-file", str(self.path), "-p", project]
        # Keep Docker CLI access to the owner's local context. Settings come from the
        # selected file; exported Compose overrides must not select a different mount.
        self.env = {k: os.environ[k] for k in ("HOME", "PATH", "DOCKER_CONFIG") if k in os.environ}

    def run(self, command, **kwargs):
        return subprocess.run(command, check=True, cwd=config.ROOT, env=self.env, **kwargs)

    def output(self, *args):
        return self.run([*self.compose, *args], stdout=subprocess.PIPE, text=True).stdout

    def require_local_engine(self):
        endpoint = self.run(["docker", "context", "inspect", "--format",
                             "{{.Endpoints.docker.Host}}"], stdout=subprocess.PIPE,
                            text=True).stdout.strip()
        if not endpoint.startswith("unix:///"):
            raise ValueError("Model administration requires a local Unix-socket Docker context")

    def inventory(self, profile):
        self.require_local_engine()
        service = SERVICES[profile]
        command = ["exec", "-T", service]
        if profile == "vllm":
            code = ("import json, urllib.request; "
                    "print(json.dumps([m['id'] for m in json.load(urllib.request.urlopen("
                    "'http://127.0.0.1:8000/v1/models', timeout=5))['data']]))")
            return json.loads(self.output(*command, "python3", "-c", code))
        table = self.output(*command, "ollama", "list")
        return [line.split()[0] for line in table.splitlines()[1:] if line.strip()]

    def download(self, model, confirmed):
        model_name(model, "cpu")
        if not confirmed:
            raise ValueError("Registry download requires --confirm-download")
        self.require_local_engine()
        running = self.output("--profile", "*", "ps", "--status", "running", "--services").splitlines()
        if {"ollama-cpu", "ollama-gpu"}.intersection(running):
            raise ValueError("Drain tasks and stop the Ollama services sharing the weights volume first")
        manifest = json.loads(self.output("--profile", "cpu", "config", "--format", "json", "ollama-cpu"))
        image = manifest["services"]["ollama-cpu"]["image"]
        volume = manifest["volumes"]["weights"]["name"]
        self.run([*self.compose, "--profile", "cpu", "create", "--no-recreate", "--no-build",
                  "--pull", "never", "ollama-cpu"])
        self.run(["docker", "run", "--rm", "--pull", "never", "--network", "bridge",
                  "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                  "--cpus", "2", "--memory", "4g", "--pids-limit", "256",
                  "-e", "OLLAMA_HOST=127.0.0.1:11434", "-e", "OLLAMA_NO_CLOUD=1",
                  "-v", volume + ":/root/.ollama", "--entrypoint", "/usr/bin/flock", image,
                  "-n", WEIGHTS_LOCK, "sh", "-ec", PULL_MODEL, "pull", model])

    def stage(self, args):
        if args.profile == "vllm":
            if args.model or args.sha256:
                raise ValueError("vLLM staging accepts a source directory; set its served name with switch")
            config.update_env(self.path, {"VLLM_MODEL_DIR": snapshot(args.source)})
            return
        model = model_name(args.model, args.profile)
        if not re.fullmatch("[0-9a-f]{64}", args.sha256 or ""):
            raise ValueError("Supply the trusted source SHA-256 with --sha256")
        with config._regular(args.source, os.O_RDONLY) as fd:
            with open(fd, "rb", closefd=False) as source:
                if source.read(4) != b"GGUF":
                    raise ValueError("Ollama staging requires a GGUF file")
                source.seek(0)
                self.require_local_engine()
                self.run([*self.compose, "exec", "-T", SERVICES[args.profile],
                          "flock", "-n", WEIGHTS_LOCK, "sh",
                          "-ec", IMPORT_GGUF, "stage", model, args.sha256], stdin=source)

    def switch(self, args):
        model = model_name(args.model, args.profile)
        overrides = {}
        for route in args.role:
            key, separator, value = route.partition("=")
            if not separator or not re.fullmatch(r"[a-z][a-z0-9_]{0,47}", key) or key in overrides:
                raise ValueError("Use unique --role routing_key=model entries")
            overrides[key] = model_name(value, args.profile)
        if len(overrides) > 128:
            raise ValueError("Too many routing keys")
        if args.profile == "vllm":
            if not self.settings.get("VLLM_MODEL_DIR"):
                raise ValueError("Stage a local safetensors snapshot before selecting vLLM")
            snapshot(self.settings["VLLM_MODEL_DIR"])
            available = {model}
        else:
            available = set(self.inventory(args.profile))
        if {model, *overrides.values()} - available:
            raise ValueError("A selected model is unavailable in this runtime")
        updates = dict(routing(args.profile), MODEL_LOCAL_NAME=model, MODEL_ROUTES="{}",
                       MODEL_LOCAL_MODELS=json.dumps(overrides, separators=(",", ":")), MODEL_FALLBACK="")
        config.update_env(self.path, updates)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=config.ROOT / ".env")
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("list", "stage", "switch", "download"):
        sub = commands.add_parser(action)
        sub.add_argument("--profile", choices=PROFILES if action != "download" else ("cpu", "gpu"),
                         required=True)
        if action in ("stage", "switch", "download"):
            sub.add_argument("--model", required=action != "stage")
        if action == "stage":
            sub.add_argument("--source", required=True, type=Path)
            sub.add_argument("--sha256")
        if action == "switch":
            sub.add_argument("--role", action="append", default=[],
                             help="Complete set of per-role overrides, e.g. research=qwen2.5:7b")
        if action == "download":
            sub.add_argument("--confirm-download", action="store_true")
    args = parser.parse_args(argv)
    try:
        runtime = Runtime(args.env_file)
        if args.action == "list":
            print(json.dumps(runtime.inventory(args.profile)))
        elif args.action == "stage":
            runtime.stage(args)
        elif args.action == "download":
            runtime.download(args.model, args.confirm_download)
        else:
            runtime.switch(args)
            print("Saved local routing. Drain active tasks and restart the selected deployment to apply.")
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Model administration failed: {exc}\n")


if __name__ == "__main__":
    main()
