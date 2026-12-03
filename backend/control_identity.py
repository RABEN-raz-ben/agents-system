"""Administrative routes for independent browser credentials."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field

from backend.cluster import Identifier
from backend.api_types import Input, Project
from relay_cluster.control_identity import ControlIdentity
from security.ingress import administrator


router = APIRouter(prefix="/api/cluster/users", dependencies=[Depends(administrator)])


class Grants(Input):
    projects: Annotated[list[Project], Field(min_length=1, max_length=16)]
    permissions: Annotated[list[Literal["read", "submit", "share"]], Field(max_length=3)] = Field(default_factory=list)


class Enrollment(Grants):
    user_id: Identifier


@router.get("")
def users(request: Request):
    return {"users": request.app.state.control_identity.users()}


@router.post("", status_code=201)
def issue(request: Request, response: Response, body: Enrollment):
    response.headers["Cache-Control"] = "no-store"
    return request.app.state.control_identity.issue(**body.model_dump())


@router.patch("/{user_id}/grants")
def configure(request: Request, user_id: Identifier, body: Grants):
    return request.app.state.control_identity.configure(user_id, **body.model_dump())


@router.post("/{user_id}/rotate")
def rotate(request: Request, response: Response, user_id: Identifier):
    response.headers["Cache-Control"] = "no-store"
    return request.app.state.control_identity.rotate(user_id)


@router.post("/{user_id}/revoke")
def revoke(request: Request, user_id: Identifier):
    return request.app.state.control_identity.revoke(user_id)


def install(app, database):
    app.state.control_identity = ControlIdentity(database)
    app.include_router(router)
