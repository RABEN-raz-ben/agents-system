"""Explicit, bounded learning allowance for one isolated loopback worker."""

from dataclasses import dataclass
import re

from .db import ClusterError

_SCOPE = "local-learning:"
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")


@dataclass(frozen=True)
class LocalLearning:
    project: str
    worker: str
    model: str
    daily_tokens: int
    rest_seconds: int

    @classmethod
    def from_env(cls, env, *, loopback):
        names = ("PROJECT", "WORKER", "MODEL", "DAILY_TOKENS", "REST_SECONDS")
        values = [env.get("RELAY_LOCAL_LEARNING_" + name) for name in names]
        if all(value is None for value in values):
            return None
        project, worker, model, daily, rest = values
        if (not loopback or env.get("VERCEL") == "1" or not all(values)
                or not _IDENTIFIER.fullmatch(project) or not _IDENTIFIER.fullmatch(worker)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}", model)):
            raise ClusterError("invalid_configuration")
        try:
            daily, rest = int(daily), int(rest)
        except ValueError:
            raise ClusterError("invalid_configuration") from None
        if not 25_000 <= daily <= 4_000_000 or not 4 <= rest <= 60:
            raise ClusterError("invalid_configuration")
        return cls(project, worker, model, daily, rest)

    def permits(self, project, session, worker, model):
        return (session is not None and project == self.project and worker == self.worker and model == self.model
                and session["worker"] in (None, worker))

    def budget(self, conn):
        reserved = conn.execute("""SELECT coalesce(sum(reserved_tokens),0)::bigint AS total FROM daily_usage
            WHERE scope IN (%s, 'learning:*') AND day=(transaction_timestamp() AT TIME ZONE 'UTC')::date""",
                                (_SCOPE + "*",)).fetchone()["total"]
        row = {"limit": self.daily_tokens, "reserved": reserved}
        return {"project": row, "cluster": row}

    def reserve(self, conn, tokens):
        """Called under the normal queue budget lock. Every attempt is charged in full."""
        budget = self.budget(conn)["cluster"]
        if budget["reserved"] + tokens > budget["limit"]:
            return False
        conn.execute("""INSERT INTO daily_usage(day,scope,reserved_tokens)
            VALUES ((transaction_timestamp() AT TIME ZONE 'UTC')::date,%s,%s)
            ON CONFLICT(day,scope) DO UPDATE SET reserved_tokens=daily_usage.reserved_tokens+EXCLUDED.reserved_tokens""",
                     (_SCOPE + "*", tokens))
        return True

    def cooling(self, conn):
        row = conn.execute("""SELECT 1 FROM learning_sessions s JOIN learning_session_attempts a ON a.session=s.id
            WHERE s.project=%s AND a.worker=%s AND
                  coalesce(a.started_at + a.settled_ms * interval '1 millisecond',a.deadline)
                      + make_interval(secs=>%s)>clock_timestamp()
            LIMIT 1""", (self.project, self.worker, self.rest_seconds)).fetchone()
        return row is not None
