"""Bounded Coordinator endpoints for enrolled workers and Relay administrators."""

from dataclasses import asdict, is_dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import Field, StrictBool

from backend.api_types import Input, Project
from security.ingress import administrator


admin = APIRouter(prefix="/api/cluster", dependencies=[Depends(administrator)])
worker = APIRouter(prefix="/api/cluster/worker")

Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")]
RequestKey = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}$")]
Kind = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,39}$")]
Token = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{16,160}$")]
JsonMap = Annotated[dict, Field(max_length=96)]
Revision = Annotated[str, Field(pattern=r"^[a-f0-9]{40}$")]
Limit = Annotated[int, Query(ge=1, le=50)]


class WorkerGrants(Input):
    projects: Annotated[list[Project], Field(min_length=1, max_length=16)]
    kinds: Annotated[list[Kind], Field(min_length=1, max_length=5)]
    max_parallel: Annotated[int, Field(strict=True, ge=1, le=4)] = 1
    max_tokens: Annotated[int, Field(strict=True, ge=1, le=96_000)] = 12_000


class Enroll(WorkerGrants):
    worker_id: Identifier


class WorkerPolicy(Input):
    active: StrictBool


class Heartbeat(Input):
    hardware: JsonMap
    models: Annotated[list[JsonMap], Field(max_length=24)]
    revision: Revision


class Lease(Input):
    task_id: Identifier
    lease_token: Token


class Checkpoint(Lease):
    checkpoint: JsonMap


class Finish(Lease):
    success: StrictBool
    result: JsonMap
    error: Kind | None = None


class Enqueue(Input):
    request_key: RequestKey
    kind: Kind
    payload: JsonMap
    requirements: JsonMap | None = None
    dependencies: Annotated[list[Identifier], Field(max_length=16)] = Field(default_factory=list)
    max_tokens: Annotated[int, Field(strict=True, ge=1, le=96_000)] = 4_000
    timeout_seconds: Annotated[int, Field(strict=True, ge=5, le=900)] = 60
    max_attempts: Annotated[int, Field(strict=True, ge=1, le=4)] = 2


class ReplayEvaluation(Input):
    request_key: RequestKey
    revision: Revision | None = None
    worker_id: Identifier | None = None


class Feedback(Input):
    receipt: JsonMap


class ReviewedEvaluation(Input):
    digest: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class Version(Input):
    expected_version: Annotated[int, Field(strict=True, ge=0, le=1_000_000)]


class Knowledge(Version):
    record: JsonMap


class LearningVersion(Input):
    generation: Annotated[int, Field(strict=True, ge=0, le=1_000_000)]


class PersonalLearningControl(LearningVersion):
    enabled: StrictBool


class LearningControllerPoll(Input):
    running: StrictBool


class ResetLearningQuota(Input):
    epoch: Annotated[str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}:[0-9]{1,15}$")]
    reserved: Annotated[int, Field(strict=True, ge=0, le=10_000_000)]


class LearningPolicy(LearningVersion):
    enabled: StrictBool
    auto_promote: StrictBool | None = None
    adaptive_enabled: StrictBool | None = None
    changed_paths: Annotated[list[str], Field(max_length=20)] | None = None


class LearningPromotion(LearningVersion):
    experiment_id: Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]


def _queue(request):
    return request.app.state.cluster_queue


def _shared(request):
    from relay_cluster.shared import SharedStore
    return SharedStore(request.app.state.cluster_db)


def _identity(request: Request):
    if getattr(request.state, "role", None) != "worker":
        raise HTTPException(401, "A valid worker key is required")
    worker_id = request.headers["x-relay-worker"]
    pins = request.headers.getlist("x-relay-cluster-id")
    if len(pins) > 1:
        raise HTTPException(403, "Coordinator identity mismatch")
    hosted = getattr(request.app.state, "control_plane", False)
    options = {"cluster_id": pins[0]} if pins else {}
    if hosted:
        options["rate_limit"] = 120
    if not _queue(request).authenticate(worker_id, request.headers["authorization"].removeprefix("Bearer "), **options):
        raise HTTPException(401, "A valid worker key is required")
    return worker_id


def _project(request, project):
    # Only explicitly shared projects can be enrolled. Registering an ID grants
    # no access to the existing SQLite project's local records.
    if getattr(request.app.state, "control_plane", False):
        _queue(request).project(project)
    else:
        request.app.state.store.conversations.project(project)
    return project


@admin.get("/overview")
def overview(request: Request):
    database = request.app.state.cluster_db
    return {"database": database.ready(), **_queue(request).status()}


@admin.put("/projects/{project}")
def register_project(request: Request, project: Project):
    if not getattr(request.app.state, "control_plane", False):
        _project(request, project)
    _queue(request).register_project(project)
    return {"project": project}


@admin.get("/projects/{project}/tasks")
def project_tasks(request: Request, project: Project):
    return {"tasks": _queue(request).tasks(_project(request, project))}


@admin.get("/projects/{project}/workers")
def project_workers(request: Request, project: Project):
    from relay_cluster.membership import Membership

    project = _project(request, project)
    with request.app.state.cluster_db.transaction() as conn:
        return {"workers": Membership.workers(conn, project)}


def _learning(request):
    from relay_cluster.learning import Learning

    return Learning(request.app.state.cluster_db)


@admin.get("/projects/{project}/learning")
def learning_status(request: Request, project: Project):
    return _learning(request).view(_project(request, project))


@admin.patch("/projects/{project}/learning")
def learning_policy(request: Request, project: Project, body: LearningPolicy):
    return _learning(request).configure(_project(request, project), **body.model_dump())


@admin.patch("/projects/{project}/learning/personal-control")
def personal_learning_control(request: Request, project: Project, body: PersonalLearningControl):
    from relay_cluster.personal_learning import checked_scope

    project = _project(request, project)
    checked_scope(request.app.state.cluster_db, project)
    return _learning(request).configure(project, body.generation, body.enabled, False, adaptive_enabled=True)


@admin.post("/projects/{project}/learning/reset-quota")
def reset_learning_quota(request: Request, project: Project, body: ResetLearningQuota):
    from relay_cluster.personal_learning import reset_quota

    project = _project(request, project)
    reset_quota(request.app.state.cluster_db, project, **body.model_dump())
    return _learning(request).view(project)


@admin.get("/projects/{project}/learning/registration/{experiment_id}")
def learning_registration(request: Request, project: Project, experiment_id: str):
    return _learning(request).registration(_project(request, project), experiment_id)


@admin.post("/projects/{project}/learning/promote")
def learning_promote(request: Request, project: Project, body: LearningPromotion):
    return _learning(request).promote(_project(request, project), **body.model_dump())


@admin.post("/projects/{project}/learning/rollback")
def learning_rollback(request: Request, project: Project, body: LearningVersion):
    return _learning(request).rollback(_project(request, project), body.generation)


@admin.post("/projects/{project}/learning/retire")
def learning_retire(request: Request, project: Project, body: LearningPromotion):
    return _learning(request).retire(_project(request, project), **body.model_dump())


@admin.post("/workers", status_code=201)
def enroll(request: Request, body: Enroll):
    for project in body.projects:
        _project(request, project)
    return _queue(request).enroll(**body.model_dump())


@admin.patch("/workers/{worker_id}")
def set_worker(request: Request, worker_id: Identifier, body: WorkerPolicy):
    outcome = _queue(request).set_worker(worker_id, body.active)
    return outcome if outcome is not None else {"id": worker_id, "active": body.active}


@admin.patch("/workers/{worker_id}/grants")
def configure_worker(request: Request, worker_id: Identifier, body: WorkerGrants):
    for project in body.projects:
        _project(request, project)
    return _queue(request).configure_worker(worker_id, **body.model_dump())


@admin.post("/workers/{worker_id}/rotate-key")
def rotate_worker(request: Request, worker_id: Identifier):
    return _queue(request).rotate_worker(worker_id)


@admin.post("/projects/{project}/tasks", status_code=202)
def enqueue(request: Request, project: Project, body: Enqueue):
    return _queue(request).enqueue(_project(request, project), **body.model_dump())


def _publishable(task):
    return (task["kind"] == "evaluation" and task["status"] == "succeeded"
            and type(task["result"]) is dict)


@admin.get("/projects/{project}/tasks/{task_id}")
def task_detail(request: Request, project: Project, task_id: Identifier):
    from relay_cluster.shared import content_digest

    task = _queue(request).task(_project(request, project), task_id)
    if _publishable(task):
        task["review_digest"] = content_digest(task["result"])
    return task


@admin.post("/projects/{project}/tasks/{task_id}/publish-evaluation")
def publish_evaluation(request: Request, project: Project, task_id: Identifier, body: ReviewedEvaluation):
    from relay_cluster.shared import SharedConflict, content_digest

    project = _project(request, project)
    task = _queue(request).task(project, task_id)
    if not _publishable(task) or content_digest(task["result"]) != body.digest:
        raise SharedConflict("Evaluation differs from the reviewed result")
    return _shared(request).put_feedback(project, task["result"], "admin")


@admin.post("/projects/{project}/tasks/{task_id}/cancel")
def cancel(request: Request, project: Project, task_id: Identifier):
    return _queue(request).cancel(_project(request, project), task_id)


@admin.post("/projects/{project}/evaluations")
def store_feedback(request: Request, project: Project, body: Feedback):
    return _shared(request).put_feedback(_project(request, project), body.receipt, "admin")


@admin.get("/projects/{project}/evaluations")
def evaluations(request: Request, project: Project, limit: Limit = 20):
    return {"evaluations": _shared(request).evaluations(_project(request, project), limit=limit)}


@admin.get("/projects/{project}/evaluations/compare")
def comparison(request: Request, project: Project, before: Identifier, after: Identifier):
    return _shared(request).compare_evaluations(_project(request, project), before, after)


@admin.post("/projects/{project}/evaluations/{run_id}/investigate")
def investigate_evaluation(request: Request, project: Project, run_id: Identifier):
    from relay_cluster.improvement import investigate

    return investigate(_shared(request), _project(request, project), run_id, "admin")


@admin.post("/projects/{project}/tasks/{task_id}/replay-evaluation")
def replay_evaluation(request: Request, project: Project, task_id: Identifier, body: ReplayEvaluation):
    return _queue(request).replay_evaluation(
        _project(request, project), task_id, body.request_key, revision=body.revision, worker_id=body.worker_id,
    )


@admin.get("/projects/{project}/knowledge")
def knowledge(request: Request, project: Project, limit: Limit = 20):
    return {"knowledge": _shared(request).knowledge(_project(request, project), limit=limit)}


@admin.post("/projects/{project}/knowledge/{item_id}")
def store_knowledge(request: Request, project: Project, item_id: Identifier, body: Knowledge):
    return _shared(request).put_knowledge(_project(request, project), item_id, body.record, body.expected_version, "admin")


@admin.post("/projects/{project}/knowledge/{item_id}/retract")
def retract_knowledge(request: Request, project: Project, item_id: Identifier, body: Version):
    return _shared(request).retract_knowledge(_project(request, project), item_id, body.expected_version, "admin")


@worker.post("/heartbeat")
def heartbeat(request: Request, body: Heartbeat, worker_id: str = Depends(_identity)):
    return _queue(request).heartbeat(worker_id, **body.model_dump())


@worker.post("/claim")
def claim(request: Request, _empty: Input, worker_id: str = Depends(_identity)):
    task = _queue(request).claim(worker_id)
    return {"task": asdict(task) if is_dataclass(task) else task}


@worker.post("/personal-learning-control")
def personal_learning_poll(request: Request, body: LearningControllerPoll, worker_id: str = Depends(_identity)):
    from relay_cluster.personal_learning import controller_poll

    return controller_poll(request.app.state.cluster_db, worker_id, body.running)


@worker.post("/renew")
def renew(request: Request, body: Lease, worker_id: str = Depends(_identity)):
    return _queue(request).renew(worker_id, **body.model_dump())


@worker.post("/checkpoint")
def checkpoint(request: Request, body: Checkpoint, worker_id: str = Depends(_identity)):
    return _queue(request).checkpoint(worker_id, **body.model_dump())


@worker.post("/finish")
def finish(request: Request, body: Finish, worker_id: str = Depends(_identity)):
    return _queue(request).finish(worker_id, **body.model_dump())


def install(app, database):
    from backend.runtime_policy import router as runtime_policies
    from relay_cluster.db import ClusterError
    from relay_cluster.queue import Queue
    from relay_cluster.shared import SharedConflict

    app.state.cluster_db = database
    app.state.cluster_queue = Queue(database)
    app.include_router(runtime_policies)
    from .cluster_proposals import router as proposals_router

    app.include_router(admin)
    app.include_router(proposals_router)
    app.include_router(worker)

    @app.exception_handler(SharedConflict)
    async def shared_conflict(request, exc):
        return JSONResponse({"detail": "Shared record changed", "code": "conflict"}, status_code=409)

    @app.exception_handler(ClusterError)
    async def cluster_error(request, exc):
        errors = {
            "disabled": (503, "Coordinator is disabled"),
            "driver_unavailable": (503, "Coordinator database driver is unavailable"),
            "database_unavailable": (503, "Coordinator database is unavailable"),
            "schema_unready": (503, "Coordinator database schema is not ready"),
            "invalid_credential": (401, "A valid browser credential is required"),
            "unauthorized": (403, "Cluster action denied"),
            "not_found": (404, "Cluster resource unavailable"),
            "conflict": (409, "Cluster state changed"),
            "stale_lease": (409, "Task lease is no longer current"),
            "capacity": (429, "Cluster capacity reached"),
            "rate_limit": (429, "Request limit reached. Retry in one minute."),
            "identity_mismatch": (403, "Coordinator identity mismatch"),
            "invalid_input": (422, "Invalid cluster request"),
            "invalid_configuration": (503, "Coordinator database configuration is invalid"),
        }
        code = exc.code if exc.code in errors else "database_unavailable"
        status, detail = errors[code]
        return JSONResponse({"detail": detail, "code": code}, status_code=status)
