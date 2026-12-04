"""Administrator-only review and explicit, metered assistance for synthetic case proposals."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import Field

from backend.api_types import Input, Project
from relay_cluster.case_proposals import CaseProposals
from security.ingress import administrator

router = APIRouter(prefix="/api/cluster/projects/{project}/learning/proposals", dependencies=[Depends(administrator)])
ProposalId = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]


class Proposal(Input):
    descriptor: Annotated[dict, Field(max_length=4)]


def _proposals(request, project):
    from backend.cluster import _project

    _project(request, project)
    return CaseProposals(request.app.state.cluster_db)


@router.get("")
def list_proposals(request: Request, project: Project):
    return _proposals(request, project).list(project)


@router.post("", status_code=201)
def propose(request: Request, project: Project, body: Proposal):
    return _proposals(request, project).create(project, body.descriptor)


@router.post("/{proposal_id}/assist", status_code=202)
def model_assistance(request: Request, project: Project, proposal_id: ProposalId):
    return _proposals(request, project).assist(project, proposal_id)


@router.post("/{proposal_id}/{action}")
def review(request: Request, project: Project, proposal_id: ProposalId, action: Literal["validate", "approve", "reject"]):
    return _proposals(request, project).transition(project, proposal_id, action)
