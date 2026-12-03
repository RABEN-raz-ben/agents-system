"""Coordinator pairing and authenticated project access for joined Relay installations."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field

from backend.cluster import Enqueue, Feedback, Identifier, Knowledge, Limit, ReviewedEvaluation, WorkerGrants, _project
from backend.api_types import Input, Project
from relay_cluster.membership import Membership
from relay_cluster.shared import SharedStore
from security.ingress import administrator

admin = APIRouter(prefix="/api/cluster", dependencies=[Depends(administrator)])
join = APIRouter(prefix="/api/cluster/join")
member = APIRouter(prefix="/api/cluster/member")

ClusterID = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
EnrollmentToken = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{43}$")]


class Invitation(WorkerGrants):
    member_id: Identifier
    worker_id: Identifier
    permissions: Annotated[list[str], Field(max_length=3)] = Field(default_factory=list)


class Exchange(Input):
    code: EnrollmentToken
    cluster_id: ClusterID
    member_token: EnrollmentToken
    worker_token: EnrollmentToken


def _authority(request):
    return request.app.state.cluster_membership


def _header(request, name):
    entries = request.headers.getlist(name)
    if len(entries) != 1:
        raise HTTPException(401, "A valid member identity is required")
    return entries[0]


def _browser(request):
    return getattr(request.state, "role", None) == "hosted_member"


def _access(request, project=None, permission="read"):
    browser = _browser(request)
    if not browser and getattr(request.state, "role", None) != "member":
        raise HTTPException(401, "A valid member identity is required")
    token = _header(request, "authorization")
    if not token.startswith("Bearer "):
        raise HTTPException(401, "A valid member identity is required")
    if browser:
        return request.app.state.control_identity.access(
            token.removeprefix("Bearer "), project=project, permission=permission,
        )
    return _authority(request).access(
        _header(request, "x-relay-member"), token.removeprefix("Bearer "),
        _header(request, "x-relay-cluster-id"), project=project, permission=permission,
    )


@join.get("/state")
def identity(request: Request):
    return _authority(request).identity()


@join.post("/exchange")
def exchange(request: Request, body: Exchange):
    return _authority(request).exchange(**body.model_dump())


@admin.post("/invitations", status_code=201)
def issue(request: Request, body: Invitation):
    return _authority(request).issue(**body.model_dump())


@admin.get("/members")
def members(request: Request):
    return {"members": _authority(request).members()}


@admin.post("/members/{member_id}/revoke")
def revoke(request: Request, member_id: Identifier):
    return _authority(request).revoke(member_id)


@admin.get("/projects/{project}/member-evaluations")
def pending_evaluations(request: Request, project: Project, limit: Limit = 20):
    return {"evaluations": _authority(request).pending_evaluations(_project(request, project), limit)}


@admin.post("/projects/{project}/member-evaluations/{run_id}/publish")
def publish_evaluation(request: Request, project: Project, run_id: ClusterID, body: ReviewedEvaluation):
    return _authority(request).publish_evaluation(_project(request, project), run_id, body.digest)


@member.get("/state")
def member_state(request: Request):
    with _access(request) as (_, principal):
        return principal


@member.get("/projects/{project}/knowledge")
def knowledge(request: Request, project: Project, limit: Limit = 20):
    with _access(request, project) as (db, _):
        return {"knowledge": SharedStore(db).knowledge(project, limit=limit)}


@member.get("/projects/{project}/evaluations")
def evaluations(request: Request, project: Project, limit: Limit = 20):
    with _access(request, project) as (db, _):
        return {"evaluations": SharedStore(db).evaluations(project, limit=limit)}


@member.get("/projects/{project}/evaluations/compare")
def comparison(request: Request, project: Project, before: ClusterID, after: ClusterID):
    with _access(request, project) as (db, _):
        return SharedStore(db).compare_evaluations(project, before, after)


@member.get("/projects/{project}/workers")
def workers(request: Request, project: Project):
    with _access(request, project) as (db, _):
        return {"workers": _authority(request).workers(db.connection, project)}


@member.get("/projects/{project}/tasks")
def tasks(request: Request, project: Project):
    with _access(request, project) as (db, principal):
        return {"tasks": _authority(request).tasks(db.connection, project, principal["member_id"], browser=_browser(request))}


@member.get("/projects/{project}/tasks/{task_id}")
def task_detail(request: Request, project: Project, task_id: Identifier):
    with _access(request, project) as (db, principal):
        return _authority(request).task(db, project, principal["member_id"], task_id, browser=_browser(request))


@member.post("/projects/{project}/tasks", status_code=202)
def enqueue(request: Request, project: Project, body: Enqueue):
    with _access(request, project, "submit") as (db, principal):
        return _authority(request).enqueue(db, principal["member_id"], project, browser=_browser(request), **body.model_dump())


@member.post("/projects/{project}/tasks/{task_id}/cancel")
def cancel(request: Request, project: Project, task_id: Identifier):
    with _access(request, project, "submit") as (db, principal):
        return _authority(request).cancel(db, principal["member_id"], project, task_id, browser=_browser(request))


@member.post("/projects/{project}/knowledge/{item_id}")
def share_knowledge(request: Request, project: Project, item_id: Identifier, body: Knowledge):
    with _access(request, project, "share") as (db, principal):
        return _authority(request).share_knowledge(
            db, principal["member_id"], project, item_id, body.record, body.expected_version, browser=_browser(request),
        )


@member.post("/projects/{project}/evaluations", status_code=202)
def submit_evaluation(request: Request, project: Project, body: Feedback):
    with _access(request, project, "share") as (db, principal):
        return _authority(request).submit_evaluation(
            db.connection, principal["member_id"], project, body.receipt, browser=_browser(request),
        )


def install(app, database):
    app.state.cluster_membership = Membership(database)
    app.include_router(admin)
    app.include_router(join)
    app.include_router(member)
