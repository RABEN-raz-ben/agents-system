"""Signed, narrowly scoped webhook intake for existing event workflows."""

import asyncio
from datetime import UTC, datetime
import hashlib
import hmac
import json
import logging
import re
import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field
from starlette.requests import ClientDisconnect

from automation.triggers import event_name
from backend.schemas import Project
from security.ingress import Windows, administrator
from security.integration_vault import redact, variants

router = APIRouter()
logger = logging.getLogger(__name__)
SIGNING_VERSION = 1
MAX_BODY = 4096
MAX_SKEW_SECONDS = 300
_ID = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
_DELIVERY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}")
_TIMESTAMP = re.compile(r"(?:0|[1-9][0-9]{0,9})")
_SIGNATURE = re.compile(r"sha256=[0-9a-f]{64}")


def signing_message(project, schedule_id, timestamp, delivery_id, body):
    prefix = f"v{SIGNING_VERSION}\n{project}\n{schedule_id}\n{timestamp}\n{delivery_id}\n"
    return prefix.encode("ascii") + body


def _now():
    return datetime.now(UTC)


def _header(request, name):
    values = request.headers.getlist(name)
    return values[0] if len(values) == 1 else ""


def _unauthorized():
    return HTTPException(401, "A valid webhook signature is required")


def _remove(vault, credential_ref):
    if credential_ref:
        try:
            vault.remove(credential_ref)
        except OSError:
            logger.warning("Could not remove a retired webhook signing key")


def _limits(request):
    # Ingress has a separate role-aware limit for /api, which signed senders do not use.
    if not hasattr(request.app.state, "automation_webhook_windows"):
        request.app.state.automation_webhook_windows = Windows()
    peer = request.client.host if request.client else "local"
    if not request.app.state.automation_webhook_windows.allowed(peer, 121):
        raise HTTPException(429, "Webhook request limit reached")


async def _read_body(request):
    if _header(request, "content-type").split(";", 1)[0].strip().lower() != "application/json":
        raise HTTPException(415, "Webhook requests require application/json")
    if request.headers.getlist("content-encoding") not in ([], ["identity"]):
        raise HTTPException(415, "Compressed webhook requests are unavailable")
    lengths = request.headers.getlist("content-length")
    if lengths and (len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,8}", lengths[0])):
        raise HTTPException(400, "Invalid content length")
    if lengths and int(lengths[0]) > MAX_BODY:
        raise HTTPException(413, "Webhook body is too large")
    body = bytearray()
    try:
        async with asyncio.timeout(5):
            async for chunk in request.stream():
                if len(body) + len(chunk) > MAX_BODY:
                    raise HTTPException(413, "Webhook body is too large")
                body.extend(chunk)
    except (TimeoutError, ClientDisconnect):
        raise HTTPException(408, "Webhook body was incomplete") from None
    return bytes(body)


def _fields(pairs):
    values = {}
    for key, value in pairs:
        if key in values:
            raise ValueError("Duplicate event field")
        values[key] = value
    return values


def _event(body):
    try:
        value = json.loads(body.decode("utf-8"), object_pairs_hook=_fields)
        if type(value) is not dict or not {"event"} <= value.keys() <= {"event", "summary"}:
            raise ValueError("Invalid event fields")
        name = event_name(value["event"])
        summary = value.get("summary", "")
        if (not isinstance(summary, str) or len(summary.encode("utf-8")) > 1024
                or any(ord(char) < 32 and char not in "\n\t" for char in summary)):
            raise ValueError("Invalid event summary")
    except (ValueError, RecursionError, UnicodeError):
        raise HTTPException(422, "Provide an event identifier and optional text summary") from None
    return name, summary


@router.post("/api/projects/{project}/automations/{schedule_id}/webhook-key",
             dependencies=[Depends(administrator)])
def rotate(request: Request, project: Project, schedule_id: _ID):
    store = request.app.state.automation_store
    vault = request.app.state.automation_webhook_vault
    key = secrets.token_urlsafe(32)
    ref = vault.put(key)
    try:
        previous = store.rotate_webhook(project, schedule_id, ref, actor="admin")
    except BaseException:
        _remove(vault, ref)
        raise
    _remove(vault, previous)
    return {"key": key, "path": f"/webhooks/automations/{project}/{schedule_id}",
            "signing_version": SIGNING_VERSION}


@router.post("/webhooks/automations/{project}/{schedule_id}", status_code=202, include_in_schema=False)
async def notify(request: Request, project: Project, schedule_id: _ID):
    _limits(request)
    timestamp = _header(request, "x-relay-timestamp")
    delivery = _header(request, "x-relay-delivery")
    signature = _header(request, "x-relay-signature")
    now = _now()
    if (not _TIMESTAMP.fullmatch(timestamp) or not _DELIVERY.fullmatch(delivery)
            or not _SIGNATURE.fullmatch(signature) or abs(int(now.timestamp()) - int(timestamp)) > MAX_SKEW_SECONDS):
        raise _unauthorized()
    store = request.app.state.automation_store
    vault = request.app.state.automation_webhook_vault
    try:
        record = store.webhook(project, schedule_id)
        ref = record["key_ref"]
        if not isinstance(ref, str):
            raise KeyError("Missing webhook signing key")
        secret = vault.get(ref)
    except (KeyError, OSError, ValueError):
        raise _unauthorized() from None
    body = await _read_body(request)
    expected = "sha256=" + hmac.new(secret.encode("ascii"),
                                    signing_message(project, schedule_id, timestamp, delivery, body),
                                    hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        raise _unauthorized()
    event, summary = _event(body)
    if event != record["event"]:
        raise HTTPException(422, "Event is outside this workflow's configured trigger")
    try:
        receipt = store.enqueue_event(project, schedule_id, key_ref=record["key_ref"], event=event,
                                      delivery_id=delivery, summary=redact(summary, variants(secret)), at=now)
    except (KeyError, PermissionError):
        # A concurrent rotation or removal invalidates an already verified signature.
        raise _unauthorized() from None
    runner = getattr(request.app.state, "automations", None)
    if receipt["state"] == "queued" and runner is not None:
        runner.wake()
    return {"id": receipt["id"], "state": receipt["state"]}
