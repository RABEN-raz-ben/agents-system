"""Run a private PostgreSQL, Relay Coordinator and learning Worker until Ctrl+C."""

import argparse
from contextlib import ExitStack
import fcntl
import os
from pathlib import Path
import re
import secrets
import stat
import signal
import subprocess
import sys
import webbrowser
from tempfile import TemporaryDirectory
from time import monotonic, sleep

import httpx

from relay_cluster.db import ClusterError, Database
from relay_cluster.queue import Queue
from relay_cluster.worker_tasks import eligible_model_name

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / ".data" / "relay-learning-main"
PROJECT = "learning-local"
WORKER = "local-computer"
HOST = "127.0.0.1"
MODEL_URL = f"http://{HOST}:11434"
PORT = 8790
PG_PORT = 55480


def private_token(path):
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        fd = None
    if fd is not None:
        with os.fdopen(fd, "w") as stream:
            stream.write(secrets.token_urlsafe(32))
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise RuntimeError("Local credential must be a private regular file owned by you.")
        token = stream.read(100).strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise RuntimeError("Local credential has an invalid format.")
    return token


def local_env(env):
    # Never inherit a live DB URL, cloud model key, worker token or proxy.
    return {key: value for key, value in env.items()
            if key in {"PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "LC_CTYPE", "DYLD_LIBRARY_PATH",
                       "SYSTEMROOT", "TZ"}}


def require_local_model(client, model):
    response = client.get(f"{MODEL_URL}/api/tags")
    response.raise_for_status()
    body = response.json()
    entries = body.get("models", []) if isinstance(body, dict) else []
    if not isinstance(entries, list) or not any(
        isinstance(entry, dict) and entry.get("name") == model
        and not (entry.get("remote_host") or entry.get("remote_model"))
        for entry in entries
    ):
        raise RuntimeError("The selected model is not installed locally; check ollama list.")


def wait_ready(process, check, label):
    deadline = monotonic() + 30
    while process.poll() is None and monotonic() < deadline:
        try:
            if check():
                return
        except httpx.TransportError:
            pass
        sleep(.25)
    raise RuntimeError(f"{label} did not start. Check the messages above and whether its port is in use.")


def stop_process(process, stop_signal, timeout):
    if process.poll() is not None:
        return
    process.send_signal(stop_signal)
    try:
        process.wait(timeout)
    except subprocess.TimeoutExpired:
        print("A local process did not shut down in time and will be stopped.", file=sys.stderr)
        process.kill()
        process.wait()


def start_process(stack, args, *, env, stop_signal=signal.SIGTERM, timeout=15):
    process = subprocess.Popen(args, cwd=ROOT, env=env, start_new_session=True)
    stack.callback(stop_process, process, stop_signal, timeout)
    return process


def prepare_coordinator(env, worker_token):
    database = Database.from_env(env)
    try:
        database.migrate()
        queue = Queue(database)
        queue.register_project(PROJECT)
        with database.transaction() as connection:
            worker = connection.execute("SELECT kinds,max_parallel,max_tokens FROM workers WHERE id=%s",
                                        (WORKER,)).fetchone()
            if not worker:
                queue.enroll_in(connection, WORKER, [PROJECT], ["learning"], 1, 16000, token=worker_token)
            else:
                members = connection.execute("SELECT project FROM memberships WHERE worker_id=%s",
                                             (WORKER,)).fetchall()
                if (worker != {"kinds": ["learning"], "max_parallel": 1, "max_tokens": 16000}
                        or members != [{"project": PROJECT}]):
                    raise RuntimeError("The saved local Worker has a different scope; no changes were made to it.")
        if not queue.authenticate(WORKER, worker_token):
            raise RuntimeError("The local Worker key does not match the saved database.")
    finally:
        database.close()


def run(model, profile, open_browser):
    if sys.platform not in {"darwin", "linux"}:
        raise RuntimeError("Use macOS, Linux, or Ubuntu in WSL2.")
    if os.geteuid() == 0:
        raise RuntimeError("Run as your regular user, without sudo.")
    env = local_env(os.environ)
    clean = subprocess.check_output(["git", "-c", "core.fsmonitor=false", "status", "--porcelain"],
                                    cwd=ROOT, text=True, env=env)
    if clean.strip():
        raise RuntimeError("Learning requires a clean Git checkout. Keep your edits and use a separate clean clone.")

    pg_bin = Path(subprocess.check_output(["pg_config", "--bindir"], text=True, env=env).strip())
    if not all((pg_bin / name).is_file() for name in ("initdb", "postgres", "pg_isready")):
        raise RuntimeError("Install PostgreSQL server tools and put its bin directory first on PATH.")
    with httpx.Client(timeout=5, trust_env=False, follow_redirects=False) as client:
        require_local_model(client, model)

    os.umask(0o077)
    if STATE.parent.is_symlink() or STATE.is_symlink():
        raise RuntimeError("Local learning state must not be a symlink.")
    STATE.mkdir(parents=True, exist_ok=True)
    info = STATE.stat()
    if info.st_mode & 0o077 or info.st_uid != os.getuid():
        raise RuntimeError("Local learning state must be private and owned by you.")
    with ExitStack() as stack:
        lock = stack.enter_context(os.fdopen(os.open(STATE / "run.lock",
                                                     os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600), "a"))
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Local learning is already running in another terminal.") from None

        data = STATE / "postgres"
        if data.is_symlink():
            raise RuntimeError("Local PostgreSQL state must not be a symlink.")
        password = private_token(STATE / "postgres.password")
        if not data.exists():
            with TemporaryDirectory(dir=STATE) as temporary:
                pending = Path(temporary) / "postgres"
                subprocess.run([pg_bin / "initdb", "-D", pending, "-U", "relay_learning",
                                "--auth=scram-sha-256", "--pwfile", STATE / "postgres.password",
                                "--no-locale", "--encoding=UTF8"],
                               check=True, env=env, stdout=subprocess.DEVNULL)
                pending.rename(data)
        database = start_process(
            stack, [pg_bin / "postgres", "-D", data, "-h", HOST, "-p", str(PG_PORT),
                    "-c", "unix_socket_directories=", "-c", "shared_buffers=16MB"],
            env=env, stop_signal=signal.SIGINT)
        wait_ready(database, lambda: subprocess.run(
            [pg_bin / "pg_isready", "-q", "-h", HOST, "-p", str(PG_PORT)],
            env=env, timeout=3).returncode == 0, "PostgreSQL")
        admin = private_token(STATE / "admin.key")
        coordinator_env = {
            **env,
            "RELAY_CLUSTER_ENABLED": "1",
            "RELAY_CLUSTER_LOCAL_DEV": "1",
            "RELAY_CONTROL_ADMIN_TOKEN": admin,
            "DATABASE_URL": f"postgresql://relay_learning:{password}@{HOST}:{PG_PORT}/postgres",
        }
        python = sys.executable
        worker_token = private_token(STATE / "worker.key")
        prepare_coordinator(coordinator_env, worker_token)
        coordinator = start_process(
            stack, [python, "-m", "uvicorn", "backend.control_plane:app",
                    "--host", HOST, "--port", str(PORT), "--no-access-log", "--no-proxy-headers"],
            env=coordinator_env)
        origin = f"http://{HOST}:{PORT}"
        client = stack.enter_context(httpx.Client(
            base_url=origin, headers={"Authorization": f"Bearer {admin}"}, timeout=5, trust_env=False))
        wait_ready(coordinator, lambda: client.get("/api/ready").is_success, "Relay Coordinator")
        worker = start_process(stack, [python, "-m", "relay_cluster.worker"], env={
            **env,
            "RELAY_COORDINATOR_URL": origin,
            "RELAY_WORKER_ID": WORKER,
            "RELAY_WORKER_TOKEN": worker_token,
            "RELAY_WORKER_MODELS": model,
            "RELAY_WORKER_MODEL_URL": MODEL_URL + "/v1",
            "RELAY_WORKER_LEARNING_PROFILE": profile,
            "RELAY_WORKER_MAX_TOKENS": "16000",
        }, timeout=100)
        print(f"\nOpen Relay at {origin}\nRead the access key privately from: {STATE / 'admin.key'}\n"
              f"Choose {PROJECT} in Continuous Learning. Press Ctrl+C to stop the local services.\n",
              flush=True)
        if open_browser:
            webbrowser.open(origin)
        while all(process.poll() is None for process in (worker, coordinator, database)):
            sleep(.5)
        raise RuntimeError("A local service exited. Check the messages above and start again.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, help="An installed local Ollama model tag")
    parser.add_argument("--profile", choices=("balanced", "dedicated"), default="balanced",
                        help="Maximum learning profile allowed on this computer")
    parser.add_argument("--no-browser", action="store_true", help="Print the URL without opening it")
    args = parser.parse_args()
    if not eligible_model_name(args.model):
        parser.error("Use a local Ollama tag with downloaded weights, for example qwen2.5:3b")
    try:
        run(args.model, args.profile, not args.no_browser)
    except KeyboardInterrupt:
        print("\nLocal Relay stopped. Study data is saved.")
    except httpx.TransportError:
        print("A local service could not be reached. Open Ollama and verify ollama list.", file=sys.stderr)
        return 1
    except httpx.HTTPStatusError as error:
        print(f"A local service rejected setup (HTTP {error.response.status_code}).", file=sys.stderr)
        return 1
    except (ClusterError, OSError, subprocess.SubprocessError, ValueError):
        print("Local setup failed. Check the PostgreSQL tools and local state; no remote setup was attempted.",
              file=sys.stderr)
        return 1
    except RuntimeError as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


def shutdown(_signal, _frame):
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGHUP, shutdown)
    raise SystemExit(main())
