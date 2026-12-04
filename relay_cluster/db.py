"""Bounded coordinator pool and provider-independent PostgreSQL schema management."""

from contextlib import contextmanager
from datetime import datetime, UTC
from pathlib import Path
import re
from urllib.parse import parse_qsl, urlsplit

import certifi

SCHEMA = 8
SCHEMA_PATH = Path(__file__).with_name("schema.sql")


class ClusterError(RuntimeError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def connection_options(url, env):
    try:
        address = urlsplit(url)
        query = parse_qsl(address.query, keep_blank_values=True, strict_parsing=True)
        host = address.hostname
        port = address.port or 5432
    except (AttributeError, TypeError, ValueError):
        raise ClusterError("invalid_configuration") from None
    if (address.scheme not in {"postgres", "postgresql"} or not host or not address.username
            or not address.path.strip("/") or "," in host or "%" in host or "/" in host or port == 0
            or address.fragment or any(key != "sslmode" for key, _ in query) or len(query) > 1):
        raise ClusterError("invalid_configuration")
    expected_host = env.get("RELAY_CLUSTER_EXPECTED_DB_HOST")
    expected_name = env.get("RELAY_CLUSTER_EXPECTED_DB_NAME")
    if (expected_host and host != str(expected_host).lower()
            or expected_name and address.path != "/" + expected_name):
        raise ClusterError("invalid_configuration")
    transport = env.get("RELAY_CLUSTER_DB_TRANSPORT", "external")
    if transport not in {"external", "render-private"}:
        raise ClusterError("invalid_configuration")
    offline = env.get("RELAY_CLUSTER_LOCAL_DEV") == "1" and host in {"127.0.0.1", "::1"}
    private = transport == "render-private"
    if private and (not expected_host or not expected_name or not re.fullmatch(r"dpg-[a-z0-9]+-[a-z]", host)
                    or offline or query and query[0][1] != "require"):
        raise ClusterError("invalid_configuration")
    if query and query[0][1] not in ({"disable", "require", "verify-full"} if offline else {"require", "verify-full"}):
        raise ClusterError("invalid_configuration")
    options = {
        "sslmode": "disable" if offline else "require" if private else "verify-full",
        "connect_timeout": 4,
        "application_name": "relay_cluster",
        "options": "-c search_path=relay_cluster,pg_catalog -c statement_timeout=4500 -c lock_timeout=1800 "
                   "-c idle_in_transaction_session_timeout=8000 -c timezone=UTC",
    }
    if not offline:
        options["ssl_min_protocol_version"] = "TLSv1.2"
    if not offline and not private:
        options["sslrootcert"] = env.get("RELAY_CLUSTER_CA_FILE") or certifi.where()
    if private:
        # A Render internal URL uses the provider's private self-signed endpoint.
        # Explicitly suppress a libpq default client root file changing require semantics.
        options["sslrootcert"] = ""
    return options


def _integer(env, name, fallback, low, high):
    try:
        value = int(env.get(name, str(fallback)))
    except (TypeError, ValueError):
        raise ClusterError("invalid_configuration") from None
    if not low <= value <= high:
        raise ClusterError("invalid_configuration")
    return value


def _expiry(raw):
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(raw)
        if value.tzinfo is None:
            raise ValueError
        return value.astimezone(UTC)
    except (TypeError, ValueError, OverflowError):
        raise ClusterError("invalid_configuration") from None


class Database:
    @classmethod
    def from_env(cls, env):
        if env.get("RELAY_CLUSTER_ENABLED") != "1":
            return None
        return cls(env.get("DATABASE_URL", ""), env)

    def __init__(self, url, env, *, serverless=False):
        options = connection_options(url, env)
        self.tls_mode = options["sslmode"]
        from .local_learning import LocalLearning

        self.local_learning = LocalLearning.from_env(env, loopback=self.tls_mode == "disable")
        if serverless and self.tls_mode == "require":
            raise ClusterError("invalid_configuration")
        size = _integer(env, "RELAY_CLUSTER_POOL_SIZE", 1 if serverless else 4, 1, 2 if serverless else 12)
        role_ceiling = _integer(env, "RELAY_CONTROL_DB_CONNECTION_LIMIT", 12, 1, 24)
        self.daily_tokens = _integer(env, "RELAY_CLUSTER_DAILY_TOKENS", 500_000, 1, 10_000_000)
        self.storage_budget = _integer(env, "RELAY_CLUSTER_STORAGE_BYTES", 1_000_000_000, 1_000_000, 100_000_000_000)
        self.expires_at = _expiry(env.get("RELAY_CLUSTER_EXPIRES_AT"))
        try:
            import psycopg
            from psycopg.rows import dict_row
            from psycopg_pool import ConnectionPool, NullConnectionPool, PoolTimeout
        except ImportError:
            raise ClusterError("driver_unavailable") from None
        class RedactedConnection(psycopg.Connection):
            @classmethod
            def connect(cls, *args, **kwargs):
                try:
                    return super().connect(*args, **kwargs)
                except psycopg.Error:
                    raise psycopg.OperationalError("Coordinator database connection failed") from None

        self.driver_error = psycopg.Error
        self.errors = {
            "database_unavailable": (PoolTimeout, psycopg.OperationalError),
            "schema_unready": (psycopg.errors.UndefinedTable, psycopg.errors.InvalidSchemaName),
            "capacity": (psycopg.errors.LockNotAvailable, psycopg.errors.QueryCanceled, psycopg.errors.DiskFull),
            "conflict": (psycopg.IntegrityError, psycopg.errors.SerializationFailure, psycopg.errors.DeadlockDetected),
        }
        def validate_runtime(connection):
            try:
                row = connection.execute("""SELECT rolsuper,rolconnlimit,
                    (SELECT max(version) FROM schema_version) AS schema FROM pg_roles WHERE rolname=current_user""").fetchone()
                if row is None or row["rolsuper"] or not 1 <= row["rolconnlimit"] <= role_ceiling:
                    raise ClusterError("invalid_configuration")
                if row["schema"] != SCHEMA:
                    raise ClusterError("schema_unready")
                connection.rollback()
            except Exception:
                connection.close()
                raise

        pool_class = NullConnectionPool if serverless else ConnectionPool
        # A function instance can disappear without a shutdown hook. Return physical
        # connections after each transaction and enforce a ceiling at PostgreSQL.
        policy = {"configure": validate_runtime} if serverless and self.tls_mode == "verify-full" else {}
        self.pool = pool_class(url, kwargs={**options, "row_factory": dict_row}, min_size=0, max_size=size,
                               timeout=2, max_waiting=4 if serverless else 0, max_idle=45,
                               reconnect_timeout=5, num_workers=1 if serverless else 2,
                               connection_class=RedactedConnection,
                               check=None if serverless else ConnectionPool.check_connection,
                               open=True, name="relay-coordinator", **policy)

    @contextmanager
    def transaction(self):
        try:
            with self.pool.connection() as connection:
                yield connection
        except tuple(error for errors in self.errors.values() for error in errors) as exc:
            for code, errors in self.errors.items():
                if isinstance(exc, errors):
                    raise ClusterError(code) from None
            raise
        except self.driver_error:
            raise ClusterError("database_operation_failed") from None

    def close(self):
        self.pool.close()

    def migrate(self):
        from .shared import SHARED_SCHEMA

        with self.transaction() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(712558420201)")
            exists = conn.execute("SELECT to_regclass('relay_cluster.schema_version') AS name").fetchone()["name"]
            if exists:
                version = conn.execute("SELECT max(version) AS version FROM relay_cluster.schema_version").fetchone()["version"]
                if version == SCHEMA:
                    return {"schema": SCHEMA, "applied": False}
                if version is None or not 1 <= version < SCHEMA:
                    raise ClusterError("schema_unready")
            else:
                conn.execute(SCHEMA_PATH.read_text())
                conn.execute(SHARED_SCHEMA)
                conn.execute("INSERT INTO cluster_policy(daily_tokens) VALUES (%s)", (self.daily_tokens,))
                conn.execute("INSERT INTO schema_version(version) VALUES (1)")
                version = 1
            for next_version in range(version + 1, SCHEMA + 1):
                conn.execute(SCHEMA_PATH.with_name(f"v{next_version}.sql").read_text())
                conn.execute("INSERT INTO schema_version(version) VALUES (%s)", (next_version,))
        return {"schema": SCHEMA, "applied": True}

    def limit_requests(self, connection, actor, maximum):
        row = connection.execute("""INSERT INTO control_request_limits(actor, minute, requests)
            VALUES (%s, date_trunc('minute', transaction_timestamp()), 1)
            ON CONFLICT(actor) DO UPDATE SET minute=EXCLUDED.minute,
                requests=CASE WHEN control_request_limits.minute=EXCLUDED.minute
                              THEN control_request_limits.requests+1 ELSE 1 END
            WHERE control_request_limits.minute<EXCLUDED.minute OR
                  (control_request_limits.minute=EXCLUDED.minute AND control_request_limits.requests<%s)
            RETURNING requests""", (actor, maximum)).fetchone()
        if row is None:
            raise ClusterError("rate_limit")

    def probe(self):
        """Verify access without creating or updating the shared schema."""
        with self.transaction() as conn:
            conn.execute("SET TRANSACTION READ ONLY")
            row = conn.execute("""SELECT COALESCE(
                (SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()), false
                ) AS tls,
                to_regclass('relay_cluster.schema_version') IS NOT NULL AS has_schema,
                to_regclass('relay_cluster.cluster_identity') IS NOT NULL AS has_identity""").fetchone()
            schema = (conn.execute("SELECT max(version) AS version FROM schema_version").fetchone()["version"]
                      if row["has_schema"] else None)
            identity = conn.execute("SELECT id FROM cluster_identity").fetchone() if row["has_identity"] else None
        return {"connected": True, "tls": row["tls"], "tls_mode": self.tls_mode, "schema": schema,
                "cluster_id": identity["id"] if identity else None}

    def ready(self):
        with self.transaction() as conn:
            row = conn.execute("""SELECT
                (SELECT max(version) FROM schema_version) AS schema,
                pg_database_size(current_database()) AS bytes""").fetchone()
        if row["schema"] != SCHEMA:
            raise ClusterError("schema_unready")
        until = (self.expires_at - datetime.now(UTC)).total_seconds() if self.expires_at else None
        return {"ready": True, **row, "storage_budget_bytes": self.storage_budget,
                "storage_warning": row["bytes"] >= self.storage_budget * 0.8,
                "expires_at": self.expires_at, "expiry_warning": until is not None and until < 7 * 86400}
