"""Authenticated operator entry points for the optional private execution broker."""

import json
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import Field

from backend.schemas import Input, Project
from execution.protocol import ExecutionError, digest
from security.ingress import administrator, writer

router = APIRouter(prefix="/api/projects/{project}/engineering", dependencies=[Depends(writer)])

Operation = Literal[
    "files.list", "files.read", "files.write", "files.patch", "files.diff", "files.import",
    "code.search", "code.dependencies", "git.status", "git.diff", "git.branch", "git.commit",
    "git.worktree", "terminal.run", "browser.check", "artifact.export", "dependency.fetch",
]


class Action(Input):
    operation: Operation
    arguments: dict = Field(default_factory=dict)
    approval: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None = None


def sensitive(action):
    return action.operation in {"git.commit", "git.worktree", "files.import", "dependency.fetch"} or (
        action.operation == "git.branch" and "name" in action.arguments
    )


def challenge(project, action):
    serialized = json.dumps({"project": project, "operation": action.operation, "arguments": action.arguments},
                            sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    return digest(serialized.encode())


def _broker(request, project):
    request.app.state.store.conversations.project(project)
    if request.app.state.execution_broker is None:
        raise ExecutionError("broker_unavailable", "The local execution broker is disabled")
    return request.app.state.execution_broker


@router.get("")
async def capabilities(request: Request, project: Project):
    return await _broker(request, project).call(project, "probe")


@router.post("/approval")
def prepare_approval(request: Request, project: Project, action: Action, role: str = Depends(administrator)):
    _broker(request, project)
    if not sensitive(action):
        raise ValueError("This operation does not need approval")
    return {"operation": action.operation, "project": project, "arguments": action.arguments,
            "approval": challenge(project, action)}


@router.post("/actions")
async def invoke(request: Request, project: Project, action: Action):
    broker = _broker(request, project)
    args = action.arguments
    store = request.app.state.store
    role = request.state.role
    if sensitive(action):
        administrator(request)
        if action.approval != challenge(project, action):
            raise ExecutionError("approval_required", "Approve the exact operation and arguments")
        store.audit(role, "engineering.approved", {"project": project, "operation": action.operation,
                                                    "approval": action.approval})
    if action.operation == "dependency.fetch":
        if set(args) != {"url", "sha256"} or not all(isinstance(value, str) for value in args.values()):
            raise ValueError("Provide a wheel URL and SHA-256")
        args = dict(args, confirmation=digest((args["url"] + "\n" + args["sha256"]).encode()))
    if action.operation in {"files.write", "files.patch", "files.import"} and not args.get("worktree"):
        result = await request.app.state.memory.manage_source(project, action.operation, args, broker=broker)
    else:
        result = await broker.call(project, action.operation, args)
    store.audit(role, "engineering.action", {"project": project, "operation": action.operation})
    return result
