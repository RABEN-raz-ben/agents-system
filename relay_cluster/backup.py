"""Signed and encrypted offline backups of the shared namespace."""

from hashlib import file_digest
import os
import re
import secrets
from pathlib import Path
import shutil
import stat
import subprocess
from tempfile import NamedTemporaryFile, TemporaryDirectory

from .contracts import matching
from .db import ClusterError, connection_options

KEY = r"[0-9A-Fa-f]{40,64}"
MAX_FILE = 2_100_000_000


def _tool(name, env):
    base = env.get("RELAY_CLUSTER_PG_BIN")
    path = str(Path(base) / name) if base and name != "gpg" else shutil.which(name)
    if not path or not Path(path).is_file():
        raise ClusterError("backup_tool_unavailable")
    return path


def _pg_env(url, env):
    from psycopg import Error
    from psycopg.conninfo import conninfo_to_dict
    options = connection_options(url, env)
    try:
        parameters = conninfo_to_dict(url, **options)
    except (Error, ValueError):
        raise ClusterError("invalid_configuration") from None
    names = {"host": "PGHOST", "port": "PGPORT", "dbname": "PGDATABASE", "user": "PGUSER",
             "password": "PGPASSWORD", "sslmode": "PGSSLMODE", "sslrootcert": "PGSSLROOTCERT",
             "ssl_min_protocol_version": "PGSSLMINPROTOCOLVERSION", "connect_timeout": "PGCONNECT_TIMEOUT"}
    safe = {key: os.environ[key] for key in ("PATH", "LANG", "DYLD_LIBRARY_PATH") if key in os.environ}
    return {**safe, **{names[key]: str(value) for key, value in parameters.items() if key in names}}


def _gpg(env, home):
    path = Path(home).absolute()
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise ClusterError("invalid_configuration")
    return [_tool("gpg", env), "--no-options", "--homedir", str(path), "--batch",
            "--no-tty", "--no-auto-key-retrieve", "--auto-key-locate", "local"]


def backup(db, url, env, target, *, recipient, signer, gpg_home):
    db.ready()
    recipient, signer = matching(recipient, KEY), matching(signer, KEY)
    target = Path(target).absolute()
    if os.path.lexists(target):
        raise ClusterError("conflict")
    temp = None
    try:
        with NamedTemporaryFile(dir=target.parent, prefix=".relay-encrypted-", delete=False) as output:
            temp = Path(output.name)
            args = [_tool("pg_dump", env), "--format=custom", "--schema=relay_cluster", "--no-owner", "--no-privileges",
                    "--no-password", "--no-comments", "--no-security-labels", "--lock-wait-timeout=4000"]
            encrypted = [*_gpg(env, gpg_home), "--trust-model", "always", "--local-user", signer,
                         "--recipient", recipient, "--sign", "--encrypt"]
            with subprocess.Popen(args, env=_pg_env(url, env), stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL) as dump:
                try:
                    result = subprocess.run(encrypted, stdin=dump.stdout, stdout=output, stderr=subprocess.DEVNULL,
                                            timeout=900, check=False)
                    dump.stdout.close()
                    if result.returncode or dump.wait(timeout=10):
                        raise ClusterError("backup_failed")
                finally:
                    if dump.poll() is None:
                        dump.kill()
            output.flush()
            os.fsync(output.fileno())
        with temp.open("rb") as stream:
            receipt = {"bytes": temp.stat().st_size, "sha256": file_digest(stream, "sha256").hexdigest()}
        if not 1 <= receipt["bytes"] <= MAX_FILE:
            raise ClusterError("backup_failed")
        # Atomic publication without replacing an existing archive.
        os.link(temp, target)
        try:
            with db.transaction() as conn:
                conn.execute("INSERT INTO audit(action) VALUES ('backup_written')")
        except ClusterError:
            return {**receipt, "recorded": False}
        return {**receipt, "recorded": True}
    except (OSError, subprocess.SubprocessError):
        raise ClusterError("backup_failed") from None
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _trusted_archive(src, tmp, env, gpg_home, signer):
    options = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    fd = os.open(src, options)
    with os.fdopen(fd, "rb") as stream:
        meta = os.fstat(stream.fileno())
        if not stat.S_ISREG(meta.st_mode) or meta.st_size > MAX_FILE:
            raise ClusterError("invalid_input")
        args = [*_gpg(env, gpg_home), "--max-output", str(MAX_FILE), "--status-fd", "2", "--decrypt"]
        with tmp.open("xb") as target:
            verify = subprocess.run(args, stdin=stream, stdout=target, stderr=subprocess.PIPE, timeout=900)
    signature_lines = (line.split() for line in verify.stderr.splitlines() if line.startswith(b"[GNUPG:] VALIDSIG "))
    believed = any(signer.upper().encode() in {parts[2].upper(), parts[-1].upper()} for parts in signature_lines)
    if verify.returncode or not believed:
        raise ClusterError("backup_signature_invalid")


def _verify_namespace(args, archive):
    def inventory(flags):
        output = subprocess.run([*args, *flags, "--list", str(archive)], capture_output=True,
                                timeout=20, check=True).stdout
        return {line.split(b";", 1)[0]: line for line in output.splitlines() if re.match(rb"^[0-9]+;", line)}

    full = inventory(())
    scoped = inventory(("--schema=relay_cluster",))
    root = {key for key, value in full.items() if re.match(rb"^[0-9]+; [0-9]+ [0-9]+ SCHEMA - relay_cluster ", value)}
    if len(root) != 1 or set(full) != set(scoped) | root:
        raise ClusterError("backup_scope_invalid")


def restore(db, url, env, archive, *, signer, gpg_home, apply=False):
    signer = matching(signer, KEY)
    with db.transaction() as conn:
        if conn.execute("SELECT to_regnamespace('relay_cluster') AS namespace").fetchone()["namespace"] is not None:
            raise ClusterError("restore_target_not_empty")
    try:
        with TemporaryDirectory(prefix="relay-restore-") as directory:
            raw = Path(directory) / "archive.dump"
            _trusted_archive(Path(archive), raw, env, gpg_home, signer)
            args = [_tool("pg_restore", env), "--no-owner", "--no-privileges"]
            # Check the authenticated archive before the destination is touched.
            _verify_namespace(args, raw)
            if not apply:
                return {"validated": True, "restored": False}
            child = _pg_env(url, env)
            subprocess.run([*args, "--dbname", child["PGDATABASE"], "--single-transaction", "--exit-on-error",
                            "--no-password", str(raw)], env=child, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=900, check=True)
    except (OSError, subprocess.SubprocessError):
        raise ClusterError("restore_failed") from None
    # Upgrade an older archive and fence restored credentials before admitting work.
    db.migrate()
    from .queue import _hash
    with db.transaction() as conn:
        conn.execute("UPDATE workers SET active=false,last_seen=NULL")
        conn.execute("UPDATE learning_policies SET enabled=false,generation=generation+1 WHERE enabled")
        conn.execute("""UPDATE learning_sessions SET state='stopped',reason='paused_after_restore',
                     ended_at=clock_timestamp() WHERE state IN ('active','paused')""")
        conn.execute("UPDATE learning_runtime_policies SET state='restore_hold' WHERE state IN ('active','pending')")
        joined = conn.execute("""UPDATE cluster_members SET revoked_at=clock_timestamp()
                                 WHERE revoked_at IS NULL RETURNING worker_id""").fetchall()
        for row in joined:
            conn.execute("UPDATE workers SET credential_hash=%s WHERE id=%s",
                         (_hash(secrets.token_urlsafe(32)), row["worker_id"]))
        conn.execute("UPDATE cluster_invitations SET revoked_at=clock_timestamp() WHERE revoked_at IS NULL")
        conn.execute("UPDATE control_users SET credential_hash=NULL WHERE credential_hash IS NOT NULL")
        conn.execute("""UPDATE tasks SET status='failed',lease_hash=NULL,lease_until=NULL,
                        error='restore_uncertain',updated_at=clock_timestamp() WHERE status='leased'""")
        conn.execute("INSERT INTO audit(action) VALUES ('database_restored')")
    return {"validated": True, "restored": True, "schema": db.ready()["schema"]}


def retention(db, *, days=30, apply=False):
    if type(days) is not int or not 7 <= days <= 365:
        raise ClusterError("invalid_input")
    with db.transaction() as conn:
        # Keep real worker outputs, evaluation evidence, knowledge and enrolment
        # audit. A read-only preview limits this operator action to known classes.
        rows = conn.execute(
            """SELECT id FROM tasks t WHERE kind='fixture' AND status IN ('succeeded','failed','cancelled')
               AND updated_at<clock_timestamp()-make_interval(days=>%s)
               AND NOT EXISTS (SELECT 1 FROM task_dependencies d WHERE d.requires_id=t.id)
               ORDER BY updated_at LIMIT 250 FOR UPDATE OF t SKIP LOCKED""", (days,),
        ).fetchall()
        audit = conn.execute(
            """SELECT id FROM audit WHERE action IN ('task_leased','lease_retry')
               AND created_at<clock_timestamp()-make_interval(days=>%s)
               ORDER BY created_at LIMIT 500 FOR UPDATE SKIP LOCKED""", (days,),
        ).fetchall()
        if apply:
            conn.execute("DELETE FROM tasks WHERE id=ANY(%s)", ([row["id"] for row in rows],))
            conn.execute("DELETE FROM audit WHERE id=ANY(%s)", ([row["id"] for row in audit],))
            conn.execute("INSERT INTO audit(action) VALUES ('operator_prune')")
    return {"fixture_tasks": len(rows), "lease_events": len(audit), "applied": apply}
