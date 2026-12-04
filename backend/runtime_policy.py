"""Administrator-only registration and approval of evidence-scoped runtime policies."""

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import Field

from backend.api_types import Input, Project
from relay_cluster.db import ClusterError
from relay_cluster.runtime_policy import HOST_FIELDS, RuntimePolicies, resolve
from security.ingress import administrator


router = APIRouter(prefix="/api/cluster/projects/{project}/learning/runtime-policies",
                   dependencies=[Depends(administrator)])
PolicyID = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]


class RuntimeProposal(Input):
    experiment_id: PolicyID
    scope: Annotated[dict, Field(max_length=8)]
    evidence: Annotated[dict, Field(max_length=14)]


class RuntimeReview(Input):
    review_digest: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


def _service(request, project):
    from backend.cluster import _project

    if request.app.state.cluster_db is None:
        raise ClusterError("disabled")
    _project(request, project)
    return RuntimePolicies(request.app.state.cluster_db)


@router.get("")
def list_policies(request: Request, project: Project):
    return {"policies": _service(request, project).list(project)}


@router.post("", status_code=201)
def stage(request: Request, project: Project, body: RuntimeProposal):
    return _service(request, project).stage(project, **body.model_dump())


@router.post("/{policy_id}/approve")
def approve(request: Request, project: Project, policy_id: PolicyID, body: RuntimeReview):
    return _service(request, project).approve(project, policy_id, body.review_digest)


@router.post("/{policy_id}/revoke")
def revoke(request: Request, project: Project, policy_id: PolicyID, body: RuntimeReview):
    return _service(request, project).revoke(project, policy_id, body.review_digest)


@router.post("/{policy_id}/rollback")
def rollback(request: Request, project: Project, policy_id: PolicyID, body: RuntimeReview):
    return _service(request, project).rollback(project, policy_id, body.review_digest)


def clean_revision(root):
    from relay_cluster.worker import _checkout_revision

    try:
        observed = _checkout_revision(root)
    except ValueError:
        return None
    return observed["sha"] if observed["dirty"] is False else None


class LocalRuntimePolicies:
    def __init__(self, db, root):
        self.db = db
        self.root = root
        self.startup_revision = clean_revision(root)

    async def select(self, project, route, runner, max_tokens, timeout_seconds):
        await runner.gateway.refresh_hardware()
        pin = runner.gateway.pinned_runtime_model()
        if not pin:
            return None
        return await asyncio.to_thread(self._resolve, project, route, runner, pin, max_tokens, timeout_seconds)

    def _resolve(self, project, route, runner, pin, max_tokens, timeout_seconds):
        from models.hardware import NativeHardwareProbe
        from relay_cluster.worker_tasks import hardware_summary

        if self.startup_revision is None or clean_revision(self.root) != self.startup_revision:
            return None
        model, context = pin
        digest = self.model_digest(runner.gateway, model)
        if digest is None:
            return None
        host = hardware_summary(NativeHardwareProbe()(), runtime=True)
        family, language = route
        scope = {"path": "conversation", "family": family, "language": language, "context_tokens": context,
                 "max_tokens": max_tokens, "timeout_seconds": timeout_seconds,
                 "hardware": {key: host[key] for key in HOST_FIELDS}, "model": model,
                 "model_digest": digest, "revision": self.startup_revision}
        try:
            with self.db.transaction() as conn:
                return resolve(conn, project, scope, runner.strategy)
        except ClusterError:
            # An optional runtime policy must not interrupt normal conversation when the Coordinator is unavailable.
            return None

    def identity_current(self, gateway, assignment):
        scope = assignment["scope"]
        return (clean_revision(self.root) == scope["revision"]
                and self.model_digest(gateway, scope["model"]) == scope["model_digest"])

    @staticmethod
    def model_digest(gateway, model):
        from lab.local_inventory import inspect_inventory

        try:
            pins, _ = inspect_inventory(gateway.settings.local_url, (model,))
            return pins.get(model)
        except ValueError:
            return None
