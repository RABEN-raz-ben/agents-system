"""Authenticated versioned memory, isolated ingestion and project-only retrieval."""

import asyncio
import base64
import binascii
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import Field, StrictBool

from backend.schemas import Input, Project
from execution.protocol import ExecutionError
from memory.ingestion import parse_document
from memory.knowledge import MAX_CONTENT, MAX_ITEMS
from security.ingress import administrator, writer

router = APIRouter(prefix="/api/projects/{project}/memory", dependencies=[Depends(writer)])
Category = Literal["requirement", "decision", "constraint", "issue", "completed_work", "preference",
                   "workflow", "solution", "lesson", "pattern", "document", "repository", "message"]
Status = Literal["active", "stale"]
Trust = Literal["user_recorded", "user_approved", "observed", "model_assumption", "untrusted"]
MemoryID = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
_UPLOAD_BYTES = 192 * 1024


class Anchor(Input):
    id: MemoryID
    revision: Annotated[int, Field(strict=True, ge=1, le=2**53 - 1)]


class Text(Input):
    title: Annotated[str, Field(min_length=1, max_length=256)]
    content: Annotated[str, Field(min_length=1, max_length=MAX_CONTENT)]
    key: Annotated[str, Field(max_length=96)] = ""
    model_context: StrictBool = False
    approve: StrictBool = False
    anchor: Anchor | None = None


class Create(Text):
    category: Category
    trust: Literal["user_recorded", "model_assumption"] = "user_recorded"


class Edit(Text):
    status: Status
    expected_revision: Annotated[int, Field(strict=True, ge=1, le=2**53 - 1)]


class SelectedMessage(Input):
    conversation: MemoryID
    message_id: Annotated[int, Field(strict=True, ge=1, le=2**53 - 1)]


class ConversationMemory(SelectedMessage):
    expected_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    title: Annotated[str, Field(min_length=1, max_length=256)]
    category: Literal["decision", "requirement", "constraint", "issue"]
    model_context: StrictBool = False


class Delete(Input):
    confirm_id: MemoryID
    expected_revision: Annotated[int, Field(strict=True, ge=1, le=2**53 - 1)]


class Upload(Input):
    filename: Annotated[str, Field(min_length=1, max_length=180)]
    content_base64: Annotated[str, Field(min_length=4, max_length=(_UPLOAD_BYTES // 3) * 4)]
    model_context: StrictBool = False


class Repository(Input):
    model_context: StrictBool = False


def memory(request):
    return request.app.state.memory


def preference(request, approved):
    administrator(request)
    if not approved:
        raise ExecutionError("approval_required", "Approve the exact long-term preference")


@router.get("")
async def overview(request: Request, project: Project, q: str = Query("", max_length=500),
                   category: Category | None = None, trust: Trust | None = None, status: Status | None = None,
                   limit: int = Query(20, ge=1, le=50), offset: int = Query(0, ge=0, le=MAX_ITEMS),
                   rerank: bool = False):
    service = memory(request)
    features = service.capabilities()
    filters = {"category": category, "trust": trust, "status": status}
    if not q.strip():
        items, total = service.knowledge.list(project, **filters, limit=limit, offset=offset)
        return {"items": items, "total": total, "method": "list", "capabilities": features}
    result = await service.find(project, q, **filters, rerank=rerank)
    joined = {}
    for hit in result["items"]:
        if hit["id"] not in joined:
            try:
                item = service.knowledge.get(project, hit["id"])
            except KeyError:
                continue
            if item["revision"] == hit["revision"] and (status is None or item["status"] == status):
                joined[hit["id"]] = dict(item, score=hit["score"], excerpt=hit["excerpt"], label=hit["label"])
    return {"items": list(joined.values())[offset:offset + limit], "total": len(joined), "method": result["method"],
            "capabilities": features}


@router.get("/export")
def export(request: Request, project: Project, limit: int = Query(25, ge=1, le=50),
           offset: int = Query(0, ge=0, le=MAX_ITEMS), include_revisions: bool = False):
    knowledge = memory(request).knowledge
    if include_revisions:
        limit = min(limit, 5)
    with knowledge.store._lock:
        items, total = knowledge.list(project, limit=limit, offset=offset)
        if include_revisions:
            items = [knowledge.get(project, item["id"], history=True) for item in items]
    return {"version": 1, "project": project, "items": items,
            "next_offset": offset + len(items) if offset + len(items) < total else None}


@router.post("", status_code=201)
def create(request: Request, project: Project, value: Create):
    if value.category == "message":
        raise ValueError("Select a conversation message to save")
    if value.category in {"document", "repository"}:
        raise ValueError("Use the document or repository import controls")
    trust = value.trust
    if value.category == "preference":
        preference(request, value.approve)
        trust = "user_approved"
    return memory(request).knowledge.create(
        project, category=value.category, trust=trust, title=value.title, content=value.content,
        evidence_key=value.key, model_context=value.model_context, actor=request.state.role,
        anchor=value.anchor.model_dump() if value.anchor else None,
    )


@router.post("/ingest", status_code=201)
async def ingest(request: Request, project: Project, value: Upload):
    service = memory(request)
    service.knowledge._project(project)
    try:
        payload = base64.b64decode(value.content_base64, validate=True)
    except (ValueError, binascii.Error):
        raise ValueError("Provide a base64-encoded document") from None
    if not 1 <= len(payload) <= _UPLOAD_BYTES:
        raise ValueError("Document exceeds the 192 KiB ingest limit")
    try:
        async with asyncio.timeout(38):
            result = await parse_document(value.filename, payload, service.broker, project)
    except TimeoutError:
        raise ExecutionError("parser_timeout", "Document extraction exceeded its deadline") from None
    sections = result["sections"]
    content = "\n\n".join(section["text"] for section in sections)
    if len(content.encode("utf-8")) > MAX_CONTENT:
        # Separators added during assembly must also fit the storage limit.
        content = content.encode("utf-8")[:MAX_CONTENT].decode("utf-8", "ignore")
    return service.knowledge.create(
        project, category="document", trust="untrusted", title=result["title"], content=content, evidence_key="",
        model_context=value.model_context, actor=request.state.role, sections=sections,
        source={"kind": "upload", "locator": value.filename, "sha256": result["sha256"],
                "format": result["format"], "truncated": result["truncated"], "bytes": len(payload)},
    )


@router.post("/quick-save", status_code=201)
def quick_save(request: Request, project: Project, value: SelectedMessage):
    return memory(request).knowledge.quick_save(project, **value.model_dump(), actor=request.state.role)


@router.post("/from-conversation", status_code=201)
def from_conversation(request: Request, project: Project, value: ConversationMemory):
    return memory(request).knowledge.from_conversation(project, **value.model_dump(), actor=request.state.role)


@router.post("/repository/refresh")
async def repository(request: Request, project: Project, value: Repository):
    return await memory(request).refresh_repository(project, value.model_context, request.state.role)


@router.get("/{key}")
def detail(request: Request, project: Project, key: MemoryID):
    return memory(request).knowledge.get(project, key, history=True)


@router.put("/{key}")
def edit(request: Request, project: Project, key: MemoryID, value: Edit):
    knowledge = memory(request).knowledge
    if knowledge.get(project, key)["category"] == "preference":
        preference(request, value.approve)
    return knowledge.update(
        project, key, expected_revision=value.expected_revision, title=value.title, content=value.content,
        evidence_key=value.key, status=value.status, model_context=value.model_context, actor=request.state.role,
        anchor=value.anchor.model_dump() if value.anchor else None,
    )


@router.delete("/{key}", dependencies=[Depends(administrator)])
def delete(request: Request, project: Project, key: MemoryID, value: Delete):
    if key != value.confirm_id:
        raise ExecutionError("conflict", "Confirm the displayed memory ID")
    memory(request).knowledge.delete(project, key, value.expected_revision, request.state.role)
    return {"deleted": key}
