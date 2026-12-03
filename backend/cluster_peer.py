"""Same-origin, local administrator interface to the pinned shared Relay."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import Field

from backend.cluster import Enqueue, Feedback, Identifier, Knowledge
from backend.schemas import Input, Project
from security.ingress import administrator
from relay_cluster.peer import PeerError

router = APIRouter(prefix="/api/cluster-peer", dependencies=[Depends(administrator)])


class Pairing(Input):
    code: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{43}$")]


class LocalNote(Input):
    local_project: Project
    note_id: Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
    expected_version: Annotated[int, Field(strict=True, ge=0, le=99)] = 0


class LocalEvaluation(Input):
    run_id: Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]


def _peer(request):
    return request.app.state.cluster_peer


@router.get("/state")
def state(request: Request):
    return _peer(request).state()


@router.post("/join")
def join(request: Request, body: Pairing):
    return _peer(request).join(body.code)


@router.post("/sync")
def sync(request: Request):
    return _peer(request).sync()


@router.get("/projects/{project}/{collection}")
def collection(request: Request, project: Project, collection: Literal["knowledge", "evaluations", "tasks", "workers"]):
    return _peer(request).member("GET", f"/projects/{project}/{collection}")


@router.get("/projects/{project}/tasks/{task_id}")
def task(request: Request, project: Project, task_id: Identifier):
    return _peer(request).member("GET", f"/projects/{project}/tasks/{task_id}")


@router.post("/projects/{project}/tasks", status_code=202)
def enqueue(request: Request, project: Project, body: Enqueue):
    return _peer(request).member("POST", f"/projects/{project}/tasks", body.model_dump())


@router.post("/projects/{project}/tasks/{task_id}/cancel")
def cancel(request: Request, project: Project, task_id: Identifier):
    return _peer(request).member("POST", f"/projects/{project}/tasks/{task_id}/cancel", {})


@router.post("/projects/{project}/knowledge/{item_id}", status_code=202)
def stage_knowledge(request: Request, project: Project, item_id: Identifier, body: Knowledge):
    return _peer(request).stage(project, "knowledge", item_id, body.record, body.expected_version)


@router.post("/projects/{project}/evaluations", status_code=202)
def stage_evaluation(request: Request, project: Project, body: Feedback):
    return _peer(request).stage(project, "evaluation", body.receipt.get("id"), body.receipt)


@router.post("/projects/{project}/local-note", status_code=202)
def stage_local_note(request: Request, project: Project, body: LocalNote):
    from relay_cluster.transfer import project_local_note

    record = project_local_note(request.app.state.store.path, body.local_project, body.note_id)
    return _peer(request).stage(project, "knowledge", body.note_id, record, body.expected_version)


@router.post("/projects/{project}/local-evaluation", status_code=202)
def stage_local_evaluation(request: Request, project: Project, body: LocalEvaluation):
    from lab.state import LabLedger
    from relay_cluster.transfer import project_ledger_receipt

    peer = _peer(request)
    if not peer.local_lab:
        raise PeerError("local_lab_unconfigured", 409)
    with LabLedger(peer.local_lab) as ledger:
        receipt = project_ledger_receipt(ledger, body.run_id)
    return peer.stage(project, "evaluation", receipt["id"], receipt)


def install(app):
    app.include_router(router)

    @app.exception_handler(PeerError)
    async def error(request, exc):
        return JSONResponse({"detail": exc.code, "code": exc.code}, status_code=exc.status)
