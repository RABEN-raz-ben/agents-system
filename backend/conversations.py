"""Authenticated project conversations and cursor-based run progress."""

import asyncio
import json
import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import Field

from backend.schemas import ConversationCreate, ConversationMessage, Project, ProjectCreate
from backend.strategy_routing import broker_strategy, continues_project_work
from execution.protocol import ExecutionError
from security.ingress import writer


RunID = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
Cursor = Annotated[int, Query(ge=0, le=2**63 - 1)]
router = APIRouter(prefix="/api/projects", dependencies=[Depends(writer)])
_RUN = "/{project}/conversations/{conversation}/runs/{run_id}"
_ACTIVE = {"queued", "running"}
_STREAM_LIMIT = 8
_STREAM_SECONDS = 25


@router.get("")
def projects(request: Request, limit: int = Query(100, ge=1, le=100), after: Project | None = None):
    return request.app.state.store.conversations.projects(limit=limit, after=after)


@router.post("", status_code=201)
def create_project(request: Request, value: ProjectCreate):
    return request.app.state.store.conversations.create_project(value.id, value.title, actor=request.state.role)


@router.get("/{project}")
def project_details(request: Request, project: Project):
    return request.app.state.store.conversations.project(project)


@router.get("/{project}/conversations")
def conversations(request: Request, project: Project, limit: int = Query(100, ge=1, le=100), before: RunID | None = None):
    return request.app.state.store.conversations.conversations(project, limit=limit, before=before)


@router.post("/{project}/conversations", status_code=201)
def create_conversation(request: Request, project: Project, value: ConversationCreate):
    return request.app.state.store.conversations.create_conversation(project, value.title, actor=request.state.role)


@router.get("/{project}/conversations/{conversation}")
def conversation(request: Request, project: Project, conversation: RunID,
                 before: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
                 limit: int = Query(100, ge=1, le=100)):
    return request.app.state.store.conversations.conversation(project, conversation, before=before, limit=limit)


@router.post("/{project}/conversations/{conversation}/messages", status_code=202)
async def send_message(request: Request, project: Project, conversation: RunID, message: ConversationMessage):
    broker = request.app.state.execution_broker
    mode = message.mode
    automatic = mode == "auto" and not message.replies
    candidate = broker_strategy(message.prompt) if automatic else mode
    if broker and automatic and candidate is None and continues_project_work(message.prompt):
        latest = request.app.state.store.conversations.conversation(project, conversation, limit=1)["runs"]
        if latest and latest[-1]["status"] == "completed":
            candidate = latest[-1].get("strategy")
    if candidate in {"application", "repository", "engineering"}:
        strategies = await broker.strategies(project) if broker else ()
        if not strategies:
            raise ExecutionError("broker_unavailable", "The execution broker is unavailable")
        if candidate not in strategies:
            raise ExecutionError("capability_denied", "The configured broker does not support this conversation mode")
        mode = candidate
    return await request.app.state.conversation_runs.submit(
        project, conversation, message.prompt, mode=mode, strength=message.strength, actor=request.state.role,
        editable_paths=message.editable_paths, replies=[reply.model_dump() for reply in message.replies],
        **({"runtime_route": (message.runtime_family, message.runtime_language)}
           if message.runtime_family is not None or message.runtime_language is not None else {}))


@router.get(_RUN)
def run(request: Request, project: Project, conversation: RunID, run_id: RunID):
    return request.app.state.store.conversations.run(project, conversation, run_id)


@router.post(_RUN + "/resume", status_code=202)
async def resume(request: Request, project: Project, conversation: RunID, run_id: RunID):
    return await request.app.state.conversation_runs.resume(project, conversation, run_id, actor=request.state.role)


@router.post(_RUN + "/cancel")
async def cancel(request: Request, project: Project, conversation: RunID, run_id: RunID):
    return await request.app.state.conversation_runs.cancel(project, conversation, run_id, actor=request.state.role)


@router.get(_RUN + "/events")
def events(request: Request, project: Project, conversation: RunID, run_id: RunID,
           after: Cursor = 0, limit: int = Query(100, ge=1, le=100)):
    return request.app.state.store.conversations.events(project, conversation, run_id, after=after, limit=limit)


@router.get(_RUN + "/stream")
async def stream(request: Request, project: Project, conversation: RunID, run_id: RunID, after: Cursor = 0):
    store = request.app.state.store.conversations
    key = (project, conversation, run_id)
    streams = request.app.state.progress_streams
    if len(streams) >= _STREAM_LIMIT:
        raise HTTPException(429, "Progress stream limit reached")
    store.status(*key)

    async def progress():
        if len(streams) >= _STREAM_LIMIT:
            return
        cursor = after
        entry = object()
        loop = asyncio.get_running_loop()
        streams.add(entry)
        deadline = loop.time() + _STREAM_SECONDS
        heartbeat = loop.time() + 8
        try:
            while loop.time() < deadline:
                # Check status first so an outcome committed between reads still gets streamed.
                signal = request.app.state.conversation_runs.progress_signal(run_id)
                active = store.status(*key) in _ACTIVE
                batch = store.events(*key, after=cursor)
                for event in batch:
                    cursor = event["id"]
                    encoded = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
                    yield f"id: {cursor}\nevent: {event['kind']}\ndata: {encoded}\n\n"
                if batch:
                    continue
                if not active:
                    return
                if loop.time() >= heartbeat:
                    yield ": heartbeat\n\n"
                    heartbeat = loop.time() + 8
                if signal is None:
                    await asyncio.sleep(0.25)
                else:
                    try:
                        await asyncio.wait_for(signal.wait(), timeout=0.25)
                    except TimeoutError:
                        pass
        except (KeyError, sqlite3.Error):
            # The authenticated snapshot endpoint exposes the sanitized underlying failure.
            return
        finally:
            streams.discard(entry)

    return StreamingResponse(progress(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})
