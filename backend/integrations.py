"""Authenticated administration, exact-action approvals and research."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field, StrictBool

from backend.schemas import Input, Project
from security.ingress import administrator, writer

router = APIRouter(prefix="/api/projects/{project}/integrations", dependencies=[Depends(writer)])
Settings = Annotated[dict, Field(max_length=48)]
ID = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,47}$")]
ApprovalID = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]


class Install(Input):
    id: ID
    kind: ID
    config: Settings


class Configure(Input):
    config: Settings


class State(Input):
    enabled: StrictBool


class SearchPolicy(State):
    expanded_discovery: StrictBool = False
    follow_links: StrictBool = False
    adaptive_research: StrictBool = False
    secondary_search: StrictBool = False


class Credential(Input):
    secret: Annotated[str, Field(min_length=1, max_length=4096)] | None


class Delete(Input):
    confirm: ID


class Action(Input):
    integration: ID
    capability: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_.-]{0,79}$")]
    arguments: dict = Field(default_factory=dict, max_length=64)
    idempotency_key: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,96}$")] | None = None


class Research(Input):
    integration: ID
    query: Annotated[str, Field(min_length=5, max_length=1200)]
    sources: list[Annotated[str, Field(max_length=512)]] = Field(default_factory=list, max_length=4)
    limit: Annotated[int, Field(strict=True, ge=1, le=4)] = 3


class Decision(Input):
    approve: StrictBool
    acknowledge_branch_race: StrictBool = False


class PullRequestSources(Input):
    integration: ID
    issue: ApprovalID
    base: ApprovalID
    head: ApprovalID
    comparison: ApprovalID


class DeliveryPins(Input):
    integration: ID
    commit: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
    candidate_id: ApprovalID
    base_revision: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    candidate_revision: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    branch: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$")]


class DeliveryReceipt(Input):
    integration: ID
    receipt: ApprovalID


class DeliveryDraft(DeliveryReceipt):
    title: Annotated[str, Field(min_length=1, max_length=240)]
    body: Annotated[str, Field(max_length=3000)]


def service(request):
    return request.app.state.integrations


@router.get("")
def list_integrations(request: Request, project: Project):
    return service(request).overview(project)


@router.post("", status_code=201)
def install(request: Request, project: Project, value: Install, role: str = Depends(administrator)):
    return service(request).install(project, value.id, value.kind, value.config, role)


@router.post("/chat-search/policy")
def chat_search_policy(request: Request, project: Project, value: SearchPolicy, role: str = Depends(administrator)):
    return service(request).state.set_automatic_chat_search(project, value.enabled, role, value.expanded_discovery,
                                                           value.follow_links, value.adaptive_research, value.secondary_search)


@router.put("/{key}")
def configure(request: Request, project: Project, key: ID, value: Configure, role: str = Depends(administrator)):
    return service(request).configure(project, key, value.config, role)


@router.post("/{key}/state")
def enable(request: Request, project: Project, key: ID, value: State, role: str = Depends(administrator)):
    return service(request).enable(project, key, value.enabled, role)


@router.put("/{key}/credential")
def rotate(request: Request, project: Project, key: ID, value: Credential, role: str = Depends(administrator)):
    return service(request).rotate(project, key, value.secret, role)


@router.delete("/{key}", status_code=204, response_class=Response)
def remove(request: Request, project: Project, key: ID, value: Delete, role: str = Depends(administrator)):
    if value.confirm != key:
        raise ValueError("Confirm the integration identifier")
    service(request).state.remove(project, key, role)
    return Response(status_code=204)


@router.post("/actions", status_code=202)
def action(request: Request, project: Project, value: Action):
    return service(request).request(project, value.integration, value.capability, value.arguments, request.state.role,
                                    idempotency_key=value.idempotency_key)


@router.post("/research", status_code=202)
def research(request: Request, project: Project, value: Research):
    return service(request).request(project, value.integration, "research.run",
                                    value.model_dump(exclude={"integration"}), request.state.role)


@router.post("/prepare-delivery", status_code=202)
async def prepare_delivery(request: Request, project: Project, value: DeliveryPins):
    pins = value.model_dump(exclude={"integration", "branch"})
    return await service(request).prepare_delivery(project, value.integration, value.branch, pins, request.state.role)


@router.post("/prepare-delivery-draft", status_code=202)
def prepare_delivery_draft(request: Request, project: Project, value: DeliveryDraft):
    return service(request).prepare_delivery_draft(project, **value.model_dump(), actor=request.state.role)


@router.post("/reconcile-delivery", status_code=202)
def reconcile_delivery(request: Request, project: Project, value: DeliveryReceipt):
    return service(request).reconcile_delivery(project, **value.model_dump(), actor=request.state.role)


@router.post("/prepare-pull-request", status_code=202)
def prepare_pull_request(request: Request, project: Project, value: PullRequestSources):
    return service(request).prepare_pull_request(project, **value.model_dump(), actor=request.state.role)


@router.post("/approvals/{key}/decision")
async def decide(request: Request, project: Project, key: ApprovalID, value: Decision,
                 role: str = Depends(administrator)):
    return await service(request).decide(project, key, value.approve, role,
                                         acknowledge_branch_race=value.acknowledge_branch_race)
