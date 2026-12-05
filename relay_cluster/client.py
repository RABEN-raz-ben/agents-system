"""Worker-side transport for the administrator-selected coordinator."""

import asyncio
import json
import re
from urllib.parse import urlsplit

import httpx

MAX_DOCUMENT = 262_144
_TOKEN = re.compile(r"[A-Za-z0-9_-]{32,160}\Z")
WORKER_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")


class CoordinatorUnavailable(RuntimeError):
    """A request may have reached the coordinator without a readable receipt."""


class CoordinatorDenied(RuntimeError):
    """The coordinator rejected the credential or refused access to the resource."""


class LeaseLost(RuntimeError):
    """Current worker session or task ownership is no longer authorized."""


def coordinator_origin(value):
    if not isinstance(value, str) or not value or value != value.strip() or not value.isascii():
        raise ValueError("Provide an HTTPS coordinator origin")
    if any(ord(char) < 33 or ord(char) == 127 or char in "\\%" for char in value):
        raise ValueError("Invalid coordinator origin")
    parsed = urlsplit(value)
    if (not parsed.hostname or parsed.username is not None or parsed.password is not None
            or parsed.path not in {"", "/"} or "?" in value or "#" in value
            or parsed.port == 0 or parsed.netloc.endswith(":")):
        raise ValueError("Use a bare coordinator origin without credentials or path")
    loopback = parsed.hostname in {"127.0.0.1", "::1"}
    if parsed.scheme != "https" and not (parsed.scheme == "http" and loopback):
        raise ValueError("Workers require HTTPS outside numeric loopback")
    return value.rstrip("/")


def _pairs(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("Duplicated JSON field")
    return value


def _bad_number(value):
    raise ValueError("Non-JSON number")


class CoordinatorClient:
    def __init__(self, url, worker_id, token, *, timeout=4, transport=None, cluster_id=None):
        origin = coordinator_origin(url)
        if not isinstance(token, str) or not _TOKEN.fullmatch(token):
            raise ValueError("Coordinator worker token is missing or invalid")
        if not isinstance(worker_id, str) or not WORKER_ID.fullmatch(worker_id):
            raise ValueError("Coordinator worker ID is missing or invalid")
        if type(timeout) not in {float, int} or not 0 < timeout <= 10:
            raise ValueError("Choose a coordinator timeout of at most ten seconds")
        if cluster_id is not None and (type(cluster_id) is not str or not re.fullmatch(r"[a-f0-9]{32}", cluster_id)):
            raise ValueError("Coordinator identity is invalid")
        self.timeout = timeout
        self._client = httpx.AsyncClient(
            base_url=origin, verify=True, trust_env=False, follow_redirects=False,
            timeout=timeout, transport=transport,
            limits=httpx.Limits(max_connections=4, max_keepalive_connections=2),
            headers={"Authorization": f"Bearer {token}", "X-Relay-Worker": worker_id,
                     "Accept": "application/json",
                     "Accept-Encoding": "identity", **({"X-Relay-Cluster-ID": cluster_id} if cluster_id else {})},
        )

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        await self._client.aclose()

    async def call(self, method, path, payload=None, *, repair_finish=False):
        # Prevent a job payload from becoming a destination or request path.
        if not isinstance(path, str) or not re.fullmatch(r"/api/cluster/[A-Za-z0-9_/-]{1,180}", path):
            raise ValueError("Invalid coordinator API path")
        body = None if payload is None else json.dumps(payload, ensure_ascii=False, allow_nan=False).encode()
        if body is not None and len(body) > MAX_DOCUMENT:
            raise ValueError("Worker request exceeds its byte limit")
        timeout = self.timeout
        if repair_finish:
            if method != "POST" or path != "/api/cluster/worker/finish":
                raise ValueError("Repair grading time is reserved for the finish endpoint")
            from .learning_artifacts import FINISH_RESERVE_SECONDS

            timeout = FINISH_RESERVE_SECONDS
        try:
            async with asyncio.timeout(timeout):
                async with self._client.stream(method, path, content=body, timeout=timeout,
                                               headers={"Content-Type": "application/json"} if body else None) as response:
                    if response.status_code in {401, 403}:
                        raise CoordinatorDenied("Worker access denied")
                    if response.status_code in {409, 410}:
                        raise LeaseLost("The coordinator no longer accepts this lease")
                    if response.status_code in {400, 404, 405, 413, 422}:
                        raise CoordinatorDenied("Coordinator API refused the worker request")
                    if response.status_code == 204:
                        return None
                    if (response.status_code not in {200, 201, 202}
                            or response.headers.get("content-encoding", "identity") != "identity"):
                        raise CoordinatorUnavailable("No valid receipt from the coordinator")
                    data = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(data) + len(chunk) > MAX_DOCUMENT:
                            raise CoordinatorUnavailable("Coordinator receipt exceeds its byte limit")
                        data.extend(chunk)
            reply = json.loads(data, object_pairs_hook=_pairs, parse_constant=_bad_number)
            if type(reply) is not dict:
                raise ValueError("Invalid receipt object")
            return reply
        except (ValueError, httpx.HTTPError, TimeoutError, RecursionError):
            # A response body or transport exception can contain a secret or task input.
            raise CoordinatorUnavailable("Unable to verify the coordinator receipt") from None
