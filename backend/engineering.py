"""Authenticated operator entry points for the optional private execution broker."""

import json
import secrets
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import Field

from backend.schemas import Input, Project
from execution.protocol import ExecutionError, digest
from security.ingress import administrator, writer

router = APIRouter(prefix="/api/projects/{project}/engineering", dependencies=[Depends(writer)])

Operation = Literal[
    "files.list", "files.read", "files.write", "files.patch", "files.diff", "files.import",
    "code.search", "code.dependencies", "git.prepare", "git.status", "git.diff", "git.branch", "git.commit",
    "git.worktree", "terminal.run", "browser.check", "artifact.export", "dependency.fetch",
    "repository.review", "repository.adopt", "repository.rollback",
    "checkout.status", "checkout.attach", "checkout.list", "checkout.read", "checkout.search", "checkout.materialize", "checkout.run",
    "environment.inspect", "environment.acquire", "environment.run",
    "application.inspect", "application.review", "application.adopt", "application.start", "application.stop",
    "application.restart", "application.status", "application.logs", "application.access", "application.export",
]
REPOSITORY_MUTATIONS = {"repository.adopt", "repository.rollback"}


LIFECYCLE = {"application.start", "application.stop", "application.restart", "application.access"}
ONE_USE_APPROVALS = REPOSITORY_MUTATIONS | LIFECYCLE | {"checkout.attach", "checkout.materialize", "environment.acquire", "application.adopt"}


class Action(Input):
    operation: Operation
    arguments: dict = Field(default_factory=dict)
    approval: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None = None


def sensitive(action):
    return action.operation in ONE_USE_APPROVALS | {"git.commit", "git.worktree", "files.import", "dependency.fetch"} or (
        action.operation == "git.branch" and "name" in action.arguments
    )


def challenge(project, action):
    serialized = json.dumps({"project": project, "operation": action.operation, "arguments": action.arguments},
                            sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    return digest(serialized.encode())


def _repository_approvals(request):
    # Issuance and claim below run on the app event loop without yielding.
    state = request.app.state
    if not hasattr(state, "repository_approvals"):
        state.repository_approvals = {}
    now = time.monotonic()
    for key, entry in list(state.repository_approvals.items()):
        if entry[0] <= now:
            del state.repository_approvals[key]
    return state.repository_approvals


def _broker(request, project):
    request.app.state.store.conversations.project(project)
    if request.app.state.execution_broker is None:
        raise ExecutionError("broker_unavailable", "The local execution broker is disabled")
    return request.app.state.execution_broker


@router.get("")
async def capabilities(request: Request, project: Project):
    return await _broker(request, project).call(project, "probe")


@router.post("/approval")
async def prepare_approval(request: Request, project: Project, action: Action, role: str = Depends(administrator)):
    broker = _broker(request, project)
    if not sensitive(action):
        raise ValueError("This operation does not need approval")
    approved = challenge(project, action)
    if action.operation in ONE_USE_APPROVALS:
        guard = None
        if action.operation in {"checkout.attach", "checkout.materialize"}:
            from execution.pinned_checkout import Attach, Select
            schema = Attach if action.operation == "checkout.attach" else Select
            review = schema.model_validate(action.arguments).model_dump()
        elif action.operation == "environment.acquire":
            from execution.development import EnvironmentPins
            pins = EnvironmentPins.model_validate(action.arguments)
            review = await broker.call(project, "environment.inspect", {})
            if review["revision"] != pins.revision or review["lock_id"] != pins.lock_id:
                raise ExecutionError("conflict", "Inspect the current source and lock before approval")
            if review["status"] != "supported" or not review["packages"]:
                raise ExecutionError("invalid_dependency", "This environment has no approvable package plan")
        elif action.operation == "application.adopt":
            review = await broker.call(project, "application.review", action.arguments)
        elif action.operation in LIFECYCLE:
            review = await broker.call(project, "application.status", {})
            pins = {"revision": review["revision"]} if action.operation in {"application.start", "application.restart"} else {}
            if action.arguments != pins or review["revision"] is None:
                raise ExecutionError("conflict", "Review the current application and lifecycle operation")
            if action.operation == "application.access" and review["instance_id"] is None:
                raise ExecutionError("app_stopped", "Start the application before requesting access")
            guard = {"revision": review["revision"], "instance_id": review["instance_id"]}
        else:
            review = await broker.call(project, "repository.review", action.arguments)
        if action.operation == "repository.adopt" and (review["truncated"] or review["status"] == "rolled_back"):
            raise ExecutionError("conflict", "This candidate cannot be adopted")
        if action.operation == "repository.rollback" and review["status"] == "verified":
            raise ExecutionError("conflict", "Only adopted changes can be rolled back")
        pending = _repository_approvals(request)
        if len(pending) >= 64:
            raise ExecutionError("limit", "There are too many outstanding action approvals")
        token = secrets.token_hex(32)
        pending[token] = (time.monotonic() + 300, approved, guard)
        return {"operation": action.operation, "project": project, "arguments": action.arguments,
                "approval": token, "review": review}
    return {"operation": action.operation, "project": project, "arguments": action.arguments, "approval": approved}


@router.post("/actions")
async def invoke(request: Request, project: Project, action: Action):
    if action.operation == "checkout.status":
        request.app.state.store.conversations.project(project)
        if action.arguments:
            raise ValueError("Checkout availability takes no arguments")
        broker = request.app.state.execution_broker
        return await broker.call(project, action.operation, {}) if broker else {"available": False, "checkout": None}
    broker = _broker(request, project)
    args = action.arguments
    store = request.app.state.store
    role = request.state.role
    if sensitive(action):
        administrator(request)
        approved = challenge(project, action)
        if action.operation in ONE_USE_APPROVALS:
            entry = _repository_approvals(request).pop(action.approval, None)
            valid = entry is not None and entry[1] == approved
            if valid and action.operation in LIFECYCLE:
                args = dict(args, _expected_state=entry[2])
        else:
            valid = action.approval == approved
        if not valid:
            raise ExecutionError("approval_required", "Approve the exact operation and arguments")
        store.audit(role, "engineering.approved", {"project": project, "operation": action.operation,
                                                    "approval": approved})
    if action.operation == "dependency.fetch":
        if set(args) != {"url", "sha256"} or not all(isinstance(value, str) for value in args.values()):
            raise ValueError("Provide a wheel URL and SHA-256")
        args = dict(args, confirmation=digest((args["url"] + "\n" + args["sha256"]).encode()))
    if action.operation in {"files.write", "files.patch", "files.import", "checkout.materialize", "repository.adopt",
                            "repository.rollback"} and not args.get("worktree"):
        result = await request.app.state.memory.manage_source(project, action.operation, args, broker=broker)
    else:
        result = await broker.call(project, action.operation, args)
    store.audit(role, "engineering.action", {"project": project, "operation": action.operation})
    return result
