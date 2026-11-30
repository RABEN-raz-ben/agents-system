from fastapi import APIRouter, Depends, HTTPException, Query, Request

from backend.schemas import (
    Confirm,
    Decision,
    FilePath,
    FileWrite,
    Note,
    NoteEdit,
    Project,
)
from memory.store import MAX_NOTES
from security.ingress import administrator, writer

router = APIRouter(prefix="/api", dependencies=[Depends(writer)])


@router.get("/projects/{project}/knowledge")
def knowledge(
    request: Request,
    project: Project,
    q: str = Query(default="", max_length=500),
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=MAX_NOTES),
):
    store = request.app.state.store
    if q.strip():
        if offset:
            raise HTTPException(
                422, "Ranked search returns its best matches in one page"
            )
        return store.search(project, "user", q, limit=min(limit, 20))
    return store.list_notes(project, "user", limit, offset=offset)


@router.get("/projects/{project}/export")
def export(request: Request, project: Project):
    return {
        "version": 1,
        "project": project,
        "documents": request.app.state.store.export_notes(project, "user"),
    }


@router.post("/projects/{project}/knowledge", status_code=201)
def add_note(request: Request, project: Project, note: Note):
    if note.scope == "agent":
        try:
            request.app.state.engine.registry[note.owner]
        except KeyError:
            raise HTTPException(422, "Choose a registered agent") from None
    return request.app.state.store.create_note(
        project, note.scope, note.owner, note.title, note.content, note.kind
    )


@router.put("/projects/{project}/knowledge/{note_id}")
def edit_note(request: Request, project: Project, note_id: str, note: NoteEdit):
    return request.app.state.store.update_note(
        note_id, project, "user", note.title, note.content
    )


@router.post(
    "/projects/{project}/knowledge/{note_id}/delete",
    dependencies=[Depends(administrator)],
)
def delete_note(
    request: Request, project: Project, note_id: str, confirmation: Confirm
):
    if confirmation.confirm_id != note_id:
        raise HTTPException(409, "Confirmation must match the displayed item")
    request.app.state.store.delete_note(note_id, project, "user")
    return {"deleted": note_id}


@router.post("/projects/{project}/files", status_code=201)
def create_file(request: Request, project: Project, file: FileWrite):
    return request.app.state.tools.invoke(
        "user", project, "files.create", file.model_dump(), {"files.create"}
    )


@router.post("/projects/{project}/files/read")
def read_file(request: Request, project: Project, file: FilePath):
    return request.app.state.tools.invoke(
        "user", project, "files.read", file.model_dump(), {"files.read"}
    )


@router.post("/projects/{project}/files/deletion-requests", status_code=201)
def request_delete(request: Request, project: Project, file: FilePath):
    return request.app.state.tools.request_delete(
        request.state.role, project, file.path
    )


@router.get("/approvals")
def approvals(request: Request, project: Project = "default"):
    return request.app.state.tools.approvals(project=project)


@router.post("/approvals/{approval_id}", dependencies=[Depends(administrator)])
def decide(request: Request, approval_id: str, decision: Decision):
    return request.app.state.tools.decide(
        approval_id, "admin", request.state.role, decision.approve
    )


@router.get("/audit", dependencies=[Depends(administrator)])
def audit(request: Request):
    return request.app.state.store.audits()
