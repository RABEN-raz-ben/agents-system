"""Project-scoped history paging, complete task exports and confirmed erasure."""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from backend.schemas import Confirm, Project
from memory.store import ActiveTaskError
from security.ingress import administrator, writer

router = APIRouter(prefix="/api/projects/{project}/history")


@router.get("")
def history(request: Request, project: Project,
            before: Annotated[str | None, Query(max_length=2048)] = None,
            limit: Annotated[int, Query(ge=1, le=100)] = 50):
    return request.app.state.store.history_page(project, before=before, limit=limit)


@router.get("/{task_id}/export")
def export(request: Request, project: Project, task_id: str, role: str = Depends(writer)):
    return request.app.state.store.export_task(project, task_id, role)


@router.post("/{task_id}/delete")
def delete(request: Request, project: Project, task_id: str,
           confirmation: Confirm, role: str = Depends(administrator)):
    if confirmation.confirm_id != task_id:
        raise HTTPException(409, "Confirmation must match the displayed task")
    try:
        request.app.state.store.delete_task(project, task_id, role)
    except ActiveTaskError as exc:
        raise HTTPException(409, str(exc)) from None
    return {"deleted": task_id}
