"""Run a disposable, SCRAM-authenticated PostgreSQL for distributed acceptance."""

import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit, urlunsplit


def pg_tool(name):
    root = os.environ.get("RELAY_TEST_PG_BIN")
    path = str(Path(root) / name) if root else shutil.which(name)
    if not path or not Path(path).is_file():
        raise RuntimeError("PostgreSQL test tools are unavailable")
    return path


def _run(argv, **kwargs):
    return subprocess.run(argv, check=True, capture_output=True, timeout=35, **kwargs)


@contextmanager
def temporary_database(*, tls=None):
    with TemporaryDirectory(prefix="relay-cluster-pg-") as directory:
        root = Path(directory).resolve()
        if any(char.isspace() for char in str(root)):
            raise RuntimeError("Use a temporary directory without whitespace")
        with socket.socket() as port:
            port.bind(("127.0.0.1", 0))
            number = port.getsockname()[1]
        password = secrets.token_urlsafe(30)
        secret = root / "password"
        secret.write_text(password + "\n")
        secret.chmod(0o600)
        state = root / "data"
        _run([pg_tool("initdb"), "-D", str(state), "-U", "relay_test", "--auth=scram-sha-256",
              "--pwfile", str(secret), "--no-locale", "--encoding=UTF8"])
        secret.unlink()
        config = f"-h 127.0.0.1 -p {number} -k {root} -c max_connections=25 -c shared_buffers=16MB -c fsync=on"
        if tls:
            cert, key = (Path(item).resolve(strict=True) for item in tls)
            if any(char.isspace() for item in (cert, key) for char in str(item)):
                raise RuntimeError("Use temporary TLS files without whitespace in the path")
            config += f" -c ssl=on -c ssl_cert_file={cert} -c ssl_key_file={key}"
        ctl = [pg_tool("pg_ctl"), "-D", str(state)]
        try:
            _run([*ctl, "-l", str(root / "server.log"), "-o", config, "-w", "start"])
            main = f"postgresql://relay_test:{password}@127.0.0.1:{number}/postgres"
            for db in ("relay_cluster_test", "relay_cluster_restore_test"):
                _run([pg_tool("createdb"), "-h", "127.0.0.1", "-p", str(number), "-U", "relay_test", db],
                     env={**os.environ, "PGPASSWORD": password})
            base = urlsplit(main)
            yield tuple(urlunsplit(base._replace(path="/" + db)) for db in ("relay_cluster_test", "relay_cluster_restore_test"))
        finally:
            subprocess.run([*ctl, "-w", "-m", "fast", "stop"], capture_output=True, timeout=20)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--migrate", action="store_true", help="Initialize the newly created test database before launching the command")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if not args.command:
        parser.error("pass a test command to run inside the disposable database scope")
    try:
        with temporary_database() as (main_dsn, restore_dsn):
            if args.migrate:
                from relay_cluster.db import Database

                database = Database(main_dsn, {"RELAY_CLUSTER_LOCAL_DEV": "1"})
                try:
                    database.migrate()
                finally:
                    database.close()
            environment = {**os.environ, "RELAY_CLUSTER_TEST_DSN": main_dsn,
                           "RELAY_CLUSTER_RESTORE_TEST_DSN": restore_dsn}
            return subprocess.call(args.command, env=environment)
    except (OSError, subprocess.SubprocessError, RuntimeError):
        print("Disposable PostgreSQL could not complete", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
