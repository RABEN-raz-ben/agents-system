"""Run a private PostgreSQL, Relay Coordinator and learning Worker until Ctrl+C."""

import argparse
from contextlib import ExitStack
import fcntl
import os
from pathlib import Path
import secrets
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
STATE = ROOT / ".data" / "learning"
PROJECT = "learning-local"
WORKER = "local-computer"
HOST = "127.0.0.1"
MODEL_URL = f"http://{HOST}:11434"
PORT = 8790
PG_PORT = 55480


def private_token(path):
    if not path.exists():
        with path.open("x") as stream:
            stream.write(secrets.token_urlsafe(32))
    return path.read_text().strip()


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
            if not connection.execute("SELECT 1 FROM workers WHERE id=%s", (WORKER,)).fetchone():
                queue.enroll_in(connection, WORKER, [PROJECT], ["learning"], 1, 16000, token=worker_token)
        if not queue.authenticate(WORKER, worker_token):
            raise RuntimeError("The local Worker key does not match the saved database.")
    finally:
        database.close()


def run(model, profile, open_browser, start_learning):
    if os.geteuid() == 0:
        raise RuntimeError("Run as your regular user, without sudo.")
    clean = subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True)
    if clean.strip():
        raise RuntimeError("Learning requires a clean Git checkout. Keep your edits and use a separate clean clone.")

    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("RELAY_", "PG", "UVICORN_", "PYTHONPATH")) and key != "VERCEL"}
    pg_bin = Path(subprocess.check_output(["pg_config", "--bindir"], text=True).strip())
    if not all((pg_bin / name).is_file() for name in ("initdb", "postgres", "pg_isready")):
        raise RuntimeError("Install the PostgreSQL server tools and put its bin directory first on PATH.")
    with httpx.Client(timeout=5, trust_env=False) as client:
        response = client.get(f"{MODEL_URL}/api/tags")
        response.raise_for_status()
        if not any(entry.get("name") == model and not (entry.get("remote_host") or entry.get("remote_model"))
                   for entry in response.json().get("models", [])):
            raise RuntimeError(f"Model missing. Open Ollama and run: ollama pull {model}")

    os.umask(0o077)
    STATE.mkdir(parents=True, exist_ok=True)
    if STATE.stat().st_mode & 0o077:
        raise RuntimeError("Make the local state private with chmod 700 .data/learning")
    with ExitStack() as stack:
        lock = stack.enter_context((STATE / "run.lock").open("a"))
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Local learning is already running in another terminal.") from None

        data = STATE / "postgres"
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
            "RELAY_LOCAL_LEARNING_PROJECT": PROJECT,
            "RELAY_LOCAL_LEARNING_WORKER": WORKER,
            "RELAY_LOCAL_LEARNING_MODEL": model,
            "RELAY_LOCAL_LEARNING_DAILY_TOKENS": "400000",
            "RELAY_LOCAL_LEARNING_REST_SECONDS": "6",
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
        if start_learning:
            learning = f"/api/cluster/projects/{PROJECT}/learning"
            response = client.get(learning)
            response.raise_for_status()
            view = response.json()
            last_state = view["sessions"][0]["state"] if view["sessions"] else None
            if last_state == "paused":
                print("The saved session is paused. Resume it from the learning panel.", flush=True)
            elif last_state not in {"waiting", "running"}:
                response = client.post(f"{learning}/sessions", json={
                    "generation": view["policy"]["generation"], "profile": profile,
                    "duration_seconds": 900, "idle_only": False, "worker": WORKER,
                })
                response.raise_for_status()
                print("Started a 15-minute learning session.", flush=True)
            else:
                print("The existing learning session is still active.", flush=True)
        print(f"\nOpen Relay at {origin}\nAccess key: {admin}\n"
              f"Choose {PROJECT} to view or control Continuous Learning. Press Ctrl+C here to shut down.\n",
              flush=True)
        if open_browser:
            webbrowser.open(origin)
        while all(process.poll() is None for process in (worker, coordinator, database)):
            sleep(.5)
        raise RuntimeError("A local service exited. Check the messages above and start again.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="qwen2.5:3b", help="An installed local Ollama model tag")
    parser.add_argument("--profile", choices=("light", "balanced"), default="light",
                        help="Maximum learning profile allowed on this computer")
    parser.add_argument("--start", action="store_true", help="Start a 15-minute session if none is active or paused")
    parser.add_argument("--no-browser", action="store_true", help="Print the URL without opening it")
    args = parser.parse_args()
    if not eligible_model_name(args.model):
        parser.error("Use a local Ollama tag with downloaded weights, for example qwen2.5:3b")
    try:
        run(args.model, args.profile, not args.no_browser, args.start)
    except KeyboardInterrupt:
        print("\nLocal Relay stopped. Study data is saved.")
    except httpx.TransportError:
        print("A local service could not be reached. Open Ollama and verify ollama list.", file=sys.stderr)
        return 1
    except httpx.HTTPStatusError as error:
        print(f"A local service rejected setup (HTTP {error.response.status_code}).", file=sys.stderr)
        return 1
    except (ClusterError, OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


def shutdown(_signal, _frame):
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGHUP, shutdown)
    raise SystemExit(main())
