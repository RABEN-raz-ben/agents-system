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
    evidence: Annotated[dict, Field(max_length=12)]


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


@router.post("/{policy_id}/rollback")
def rollback(request: Request, project: Project, policy_id: PolicyID, body: RuntimeReview):
    return _service(request, project).rollback(project, policy_id, body.review_digest)


class LocalRuntimePolicies:
    def __init__(self, db, root):
        self.db = db
        self.root = root

    async def select(self, project, route, runner, max_tokens, timeout_seconds):
        await runner.gateway.refresh_hardware()
        pin = runner.gateway.pinned_runtime_model()
        if not pin:
            return None
        return await asyncio.to_thread(self._resolve, project, route, runner, pin, max_tokens, timeout_seconds)

    def _resolve(self, project, route, runner, pin, max_tokens, timeout_seconds):
        from backend.build_info import read_source_checkout
        from models.hardware import NativeHardwareProbe
        from relay_cluster.worker_tasks import hardware_summary

        checkout = read_source_checkout(self.root)
        if checkout.get("tracked_changes") is not False:
            return None
        model, context = pin
        digest = self.model_digest(runner.gateway, model)
        if digest is None:
            return None
        host = hardware_summary(NativeHardwareProbe()())
        family, language = route
        scope = {"path": "conversation", "family": family, "language": language, "context_tokens": context,
                 "max_tokens": max_tokens, "timeout_seconds": timeout_seconds,
                 "hardware": {key: host[key] for key in HOST_FIELDS}, "model": model,
                 "model_digest": digest, "revision": checkout["commit"]}
        try:
            with self.db.transaction() as conn:
                return resolve(conn, project, scope, runner.strategy)
        except ClusterError:
            # An optional runtime policy must not interrupt normal conversation when the Coordinator is unavailable.
            return None

    @staticmethod
    def model_digest(gateway, model):
        from lab.local_inventory import inspect_inventory

        try:
            pins, _ = inspect_inventory(gateway.settings.local_url, (model,))
            return pins.get(model)
        except ValueError:
            return None
