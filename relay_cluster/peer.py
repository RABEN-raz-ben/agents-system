"""A local Relay installation paired to one pinned shared coordinator."""

import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import stat
from tempfile import NamedTemporaryFile
from threading import Lock, RLock
from time import monotonic

import httpx

from lab.state import private_directory
from security.integration_vault import Vault
from .client import CoordinatorClient, MAX_DOCUMENT, WORKER_ID, _bad_number, _pairs, coordinator_origin
from .shared import SharedConflict, content_digest
from .transfer import Outbox, TransferRejected, TransferUnavailable, validate_operation

CLUSTER_ID = re.compile(r"[a-f0-9]{32}")
SECRET = re.compile(r"[A-Za-z0-9_-]{43}")
BASE = "/api/cluster"
_MEMBER = BASE + "/member"
EMPTY_GRANT = {"projects": [], "permissions": []}


class PeerError(RuntimeError):
    def __init__(self, code, status):
        self.code, self.status = code, status
        super().__init__(code)


def peer_config(env):
    url = env.get("RELAY_SHARED_URL")
    pin = env.get("RELAY_SHARED_CLUSTER_ID")
    if not url and not pin:
        return None
    if not url or not pin or not CLUSTER_ID.fullmatch(pin):
        raise ValueError("Set a coordinator origin and its 32-character shared cluster ID")
    if env.get("RELAY_CLUSTER_ENABLED") == "1" or env.get("DATABASE_URL"):
        raise ValueError("A shared companion uses the coordinator API")
    worker = env.get("RELAY_SHARED_WORKER", "1")
    if worker not in {"0", "1"}:
        raise ValueError("Choose whether this companion runs a Worker")
    local_lab = env.get("RELAY_SHARED_LAB_HOME")
    if local_lab and not Path(local_lab).is_absolute():
        raise ValueError("Use an absolute private Laboratory directory")
    return coordinator_origin(url), pin, worker == "1"


class Peer:
    def __init__(self, home, config, env, transport=None):
        self.origin, self.cluster_id, self.worker_enabled = config
        self.path = private_directory(home) / "membership.json"
        self.vault = Vault(self.path.parent / "credentials")
        self.local_lab = env.get("RELAY_SHARED_LAB_HOME")
        self.client = httpx.Client(base_url=self.origin, verify=True, trust_env=False, follow_redirects=False,
                                   timeout=4, transport=transport, limits=httpx.Limits(max_connections=6, max_keepalive_connections=3),
                                   headers={"Accept": "application/json", "Accept-Encoding": "identity"})
        self._file_lock = RLock()
        self._sync_lock = Lock()
        self._worker_task = None
        self.worker_state = "waiting" if self.worker_enabled else "disabled"
        self._worker_env = dict(env)

    def close(self):
        self.client.close()

    def _read(self):
        with self._file_lock:
            try:
                fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except FileNotFoundError:
                return None
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid()
                        or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 8192):
                    raise PeerError("invalid_local_membership", 503)
                try:
                    value = json.loads(stream.read(8193), object_pairs_hook=_pairs, parse_constant=_bad_number)
                except (ValueError, UnicodeError, RecursionError):
                    raise PeerError("invalid_local_membership", 503) from None
            if type(value) is not dict or value.get("origin") != self.origin or value.get("cluster_id") != self.cluster_id:
                raise PeerError("membership_pinned_elsewhere", 409)
            try:
                reference = value["credential_ref"]
                credentials = json.loads(self.vault.get(reference))
                if (type(credentials) is not dict or set(credentials) != {"member_token", "worker_token"}
                        or any(type(secret) is not str or not SECRET.fullmatch(secret) for secret in credentials.values())):
                    raise ValueError
                value.update(credentials)
            except (OSError, ValueError, TypeError, KeyError, RecursionError):
                raise PeerError("invalid_local_membership", 503) from None
            if value.get("member_id") is not None:
                self._grant(value)
            return value

    def _outbox(self, profile):
        # Retain unsent records with the originating identity after re-enrollment.
        binding = sha256((self.cluster_id + profile["member_token"]).encode()).hexdigest()[:24]
        return Outbox(self.path.parent / ("outbox-" + binding))

    def _write(self, value):
        temporary = None
        with self._file_lock:
            stored = dict(value)
            credentials = {key: stored.pop(key) for key in ("member_token", "worker_token")}
            created = "credential_ref" not in stored
            if created:
                stored["credential_ref"] = self.vault.put(json.dumps(credentials, separators=(",", ":")))
            reference = stored["credential_ref"]
            published = False
            try:
                with NamedTemporaryFile(dir=self.path.parent, prefix=".membership-", delete=False) as stream:
                    temporary = Path(stream.name)
                    os.fchmod(stream.fileno(), 0o600)
                    stream.write(json.dumps(stored, ensure_ascii=True, allow_nan=False).encode())
                    stream.flush()
                    os.fsync(stream.fileno())
                temporary.replace(self.path)
                published = True
                directory = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            except BaseException:
                if created and not published:
                    self.vault.remove(reference)
                raise
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
            return reference

    def _call(self, method, url, payload=None, headers=None):
        if not re.fullmatch(r"/api/cluster/[A-Za-z0-9_/-]{1,230}", url):
            raise PeerError("invalid_shared_path", 422)
        try:
            deadline = monotonic() + 6
            with self.client.stream(method, url, json=payload, headers=headers) as response:
                status = response.status_code
                if status in {401, 403}:
                    raise PeerError("shared_access_denied", 403)
                if status in {409, 410}:
                    raise PeerError("shared_conflict", 409)
                if status in {400, 404, 405, 413, 422}:
                    raise PeerError("shared_request_refused", status)
                if (status not in {200, 201, 202}
                        or response.headers.get("content-encoding", "identity") != "identity"):
                    raise PeerError("coordinator_unavailable", 503)
                body = bytearray()
                for chunk in response.iter_bytes(chunk_size=16384):
                    body.extend(chunk)
                    if len(body) > MAX_DOCUMENT or monotonic() >= deadline:
                        raise PeerError("coordinator_unavailable", 503)
                result = json.loads(body, object_pairs_hook=_pairs, parse_constant=_bad_number)
                if type(result) is not dict:
                    raise PeerError("coordinator_unavailable", 503)
                return result
        except (ValueError, httpx.HTTPError, RecursionError):
            raise PeerError("coordinator_unavailable", 503) from None

    def _verify_identity(self):
        identity = self._call("GET", BASE + "/join/state")
        if identity.get("cluster_id") != self.cluster_id or identity.get("protocol") != 1:
            raise PeerError("coordinator_identity_mismatch", 409)

    def _grant(self, info):
        if (info.get("cluster_id") != self.cluster_id or any(
                type(info.get(key)) is not str or not WORKER_ID.fullmatch(info[key])
                for key in ("member_id", "worker_id")) or type(info.get("projects")) is not list
                or len(info["projects"]) > 16 or any(type(project) is not str or not WORKER_ID.fullmatch(project)
                                                      for project in info["projects"])
                or type(info.get("permissions")) is not list
                or any(type(permission) is not str or permission not in {"read", "submit", "share"}
                       for permission in info["permissions"])):
            raise PeerError("unverified_shared_membership", 409)
        return {key: info[key] for key in ("member_id", "worker_id", "projects", "permissions")}

    def join(self, code):
        if not SECRET.fullmatch(code):
            raise PeerError("invalid_invitation", 422)
        with self._file_lock:
            prior = self._read()
            if prior and prior.get("member_id") and not prior.get("revoked"):
                raise PeerError("already_joined", 409)
            self._verify_identity()
            checksum = sha256(code.encode()).hexdigest()
            pending = (prior if prior and not prior.get("member_id") and prior.get("invite_hash") == checksum else
                       {"origin": self.origin, "cluster_id": self.cluster_id, "invite_hash": checksum,
                        "member_token": secrets.token_urlsafe(32), "worker_token": secrets.token_urlsafe(32)})
            pending["credential_ref"] = self._write(pending)
            if prior and not prior.get("member_id") and prior["credential_ref"] != pending["credential_ref"]:
                self.vault.remove(prior["credential_ref"])
            try:
                response = self._call("POST", BASE + "/join/exchange", {
                    "code": code, "cluster_id": self.cluster_id, "member_token": pending["member_token"],
                    "worker_token": pending["worker_token"],
                })
            except PeerError as exc:
                if exc.status < 500 and exc.status != 429:
                    if prior and prior.get("member_id"):
                        self._write(prior)
                    else:
                        self.path.unlink(missing_ok=True)
                    self.vault.remove(pending["credential_ref"])
                raise
            if response.get("cluster_id") != self.cluster_id:
                raise PeerError("coordinator_identity_mismatch", 409)
            candidate = {**pending, "member_id": response.get("member_id")}
            fresh = self._member_call(candidate, "GET", "/state")
            grant = self._grant(fresh)
            if grant["member_id"] != candidate["member_id"] or response.get("worker_id") != grant["worker_id"]:
                raise PeerError("unverified_shared_membership", 409)
            pending.pop("invite_hash", None)
            self._write({**pending, **grant})
            if prior and prior.get("member_id") and prior["credential_ref"] != pending["credential_ref"]:
                self.vault.remove(prior["credential_ref"])
        return self.state()

    def _member_call(self, profile, method, path, payload=None):
        if not profile or not profile.get("member_id") or profile.get("revoked"):
            raise PeerError("shared_access_denied", 403)
        return self._call(method, _MEMBER + path, payload, {
            "Authorization": "Bearer " + profile["member_token"], "X-Relay-Member": profile["member_id"],
            "X-Relay-Cluster-ID": self.cluster_id,
        })

    def state(self):
        data = self._read()
        grant = EMPTY_GRANT
        if not data:
            status = "unpaired"
        elif not data.get("member_id"):
            status = "pending"
        elif data.get("revoked"):
            status = "revoked"
        else:
            try:
                fresh = self._grant(self._member_call(data, "GET", "/state"))
                if fresh["member_id"] != data["member_id"] or fresh["worker_id"] != data["worker_id"]:
                    raise PeerError("unverified_shared_membership", 409)
                with self._file_lock:
                    if self._read() == data and any(data[key] != value for key, value in fresh.items()):
                        self._write({**data, **fresh})
                grant, status = fresh, "connected"
            except PeerError as exc:
                if exc.status == 403:
                    with self._file_lock:
                        if self._read() == data:
                            self._write({**data, "revoked": True, **EMPTY_GRANT})
                    status = "revoked"
                else:
                    grant, status = self._grant(data), "offline"
        pending = self._outbox(data).status() if data and data.get("member_id") else []
        return {"configured": True, "coordinator_url": self.origin, "cluster_id": self.cluster_id,
                "status": status, "worker_enabled": self.worker_enabled, "worker_state": self.worker_state,
                "pending": sum(row["state"] == "pending" for row in pending),
                "conflicts": sum(row["state"] != "pending" for row in pending), **grant}

    def member(self, method, path, payload=None):
        return self._member_call(self._read(), method, path, payload)

    def stage(self, project, kind, item, record, expected_version=None):
        profile = self._read()
        state = self.state()
        if (not profile or not profile.get("member_id") or state["status"] not in {"connected", "offline"} or project not in state["projects"]
                or "share" not in state["permissions"]):
            raise PeerError("shared_access_denied", 403)
        operation = {"project": project, "kind": kind, "item": item, "record": record, "expected_version": expected_version}
        try:
            validate_operation(operation)
            if kind == "knowledge" and record["verification"] == "verified":
                raise ValueError
            with self._file_lock:
                current = self._read()
                if not current or current.get("revoked") or current["member_token"] != profile["member_token"]:
                    raise PeerError("shared_membership_changed", 409)
                key = self._outbox(profile).stage(operation)
        except (ValueError, TypeError, KeyError, RecursionError):
            raise PeerError("invalid_shared_record", 422) from None
        return {"status": "queued", "receipt": key}

    def sync(self):
        with self._sync_lock:
            profile = self._read()
            if not profile or not profile.get("member_id") or profile.get("revoked"):
                raise PeerError("shared_access_denied", 403)

            self._verify_identity()

            def publish(operation):
                base = "/projects/" + operation["project"]
                kind = operation["kind"]
                record = operation["record"]
                path = (base + "/evaluations" if kind == "evaluation" else
                        base + "/knowledge/" + operation["item"])
                payload = ({"receipt": record} if kind == "evaluation" else
                           {"record": record, "expected_version": operation["expected_version"]})
                try:
                    result = self._member_call(profile, "POST", path, payload)
                except PeerError as exc:
                    if exc.status == 409:
                        try:
                            self._verify_identity()
                        except PeerError:
                            raise TransferUnavailable("Shared identity unavailable") from None
                        raise SharedConflict("Shared conflict") from None
                    if exc.status == 503 or exc.status == 403 and self.state()["status"] != "connected":
                        raise TransferUnavailable("Shared coordinator unavailable") from None
                    raise TransferRejected("Shared write refused") from None
                if result.get("id") != operation["item"] or result.get("digest") != content_digest(record):
                    raise TransferUnavailable("Missing matching shared receipt")
            return self._outbox(profile).flush(publish, limit=8)

    async def _run_worker(self, profile):
        from .worker import Settings, Worker, _checkout_revision

        env = {**self._worker_env, "RELAY_COORDINATOR_URL": self.origin, "RELAY_WORKER_ID": profile["worker_id"],
               "RELAY_WORKER_TOKEN": profile["worker_token"]}
        settings = Settings.from_env(env)
        revision = await asyncio.to_thread(_checkout_revision)
        async with CoordinatorClient(self.origin, settings.worker_id, settings.token, cluster_id=self.cluster_id) as client:
            await Worker(settings, client, revision, revision_probe=_checkout_revision).serve()

    async def supervise(self):
        try:
            while True:
                try:
                    state = await asyncio.to_thread(self.state)
                    if self._worker_task is not None and self._worker_task.done():
                        await asyncio.gather(self._worker_task, return_exceptions=True)
                        self._worker_task = None
                        self.worker_state = "unavailable"
                    if state["status"] == "connected":
                        if self.worker_enabled and self._worker_task is None:
                            profile = await asyncio.to_thread(self._read)
                            self._worker_task = asyncio.create_task(self._run_worker(profile))
                            self.worker_state = "running"
                        if state["pending"]:
                            await asyncio.to_thread(self.sync)
                    elif state["status"] == "revoked" and self._worker_task is not None:
                        self._worker_task.cancel()
                        await asyncio.gather(self._worker_task, return_exceptions=True)
                        self._worker_task = None
                        self.worker_state = "waiting"
                except (PeerError, OSError):
                    # Preserve private Relay service and queued approved records while disconnected.
                    pass
                await asyncio.sleep(3)
        finally:
            if self._worker_task is not None:
                self._worker_task.cancel()
                await asyncio.gather(self._worker_task, return_exceptions=True)
                self._worker_task = None
