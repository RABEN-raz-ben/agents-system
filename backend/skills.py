"""Authenticated lifecycle and execution of declarative, project-scoped skills."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import Field

from backend.schemas import Input, Project
from security.ingress import administrator, writer
from tools.engineering_skills import skill_catalog


router = APIRouter(prefix="/api/projects/{project}/skills", dependencies=[Depends(writer)])
Scope = Literal["project", "global"]
Slug = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,47}$")]
Version = Annotated[int, Field(strict=True, ge=1, le=2**31 - 1)]
Generation = Annotated[int, Field(strict=True, ge=0, le=2**31 - 1)]


class Draft(Input):
    definition: dict
    expected_generation: Generation


class Review(Input):
    version: Version
    expected_generation: Generation


class Run(Input):
    version: Version
    inputs: dict = Field(default_factory=dict)


class Parameterize(Input):
    step: Annotated[int, Field(strict=True, ge=0, le=5)]
    argument: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")]
    trigger: Annotated[str, Field(min_length=1, max_length=160)]


class Derive(Input):
    parameterize: Parameterize | None = None
    receipt_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
    slug: Slug
    expected_generation: Generation


def service(request, project):
    request.app.state.store.conversations.project(project)
    return request.app.state.skills


@router.get("")
def catalog(request: Request, project: Project):
    registry = service(request, project).registry
    return {"items": registry.list(project), "capabilities": registry.catalog()}


@router.get("/engineering")
def engineering_catalog(request: Request, project: Project):
    service(request, project)
    return {"items": skill_catalog()}


@router.get("/receipts")
def receipts(request: Request, project: Project, limit: int = Query(20, ge=1, le=64)):
    return {"items": service(request, project).receipts(project, limit)}


@router.get("/discover")
def discover(request: Request, project: Project, q: str = Query(min_length=1, max_length=500)):
    return {"items": service(request, project).registry.discover(project, q)}


@router.get("/{scope}/{slug}")
def detail(request: Request, project: Project, scope: Scope, slug: Slug, version: int | None = Query(None, ge=1)):
    return service(request, project).registry.get(project, scope, slug, version)


@router.post("/derive", status_code=201)
def derive(request: Request, project: Project, body: Derive, role: str = Depends(administrator)):
    return service(request, project).derive(project, body.slug, body.receipt_id,
                                            expected_generation=body.expected_generation, actor=role,
                                            parameterize=body.parameterize.model_dump() if body.parameterize else None)


@router.post("/{scope}/{slug}/draft", status_code=201)
def draft(request: Request, project: Project, scope: Scope, slug: Slug, body: Draft, role: str = Depends(administrator)):
    return service(request, project).registry.draft(project, scope, slug, body.definition,
                                                    expected_generation=body.expected_generation, actor=role)


@router.post("/{scope}/{slug}/run")
def run(request: Request, project: Project, scope: Scope, slug: Slug, body: Run, role: str = Depends(writer)):
    return service(request, project).execute(project, scope, slug, body.version, body.inputs, actor=role)


@router.post("/{scope}/{slug}/{operation}")
def review(request: Request, project: Project, scope: Scope, slug: Slug,
           operation: Literal["validate", "test", "enable", "disable", "rollback"], body: Review,
           role: str = Depends(administrator)):
    registry = service(request, project).registry
    invoke = {"validate": registry.validate, "test": registry.test, "enable": registry.enable,
              "disable": registry.disable, "rollback": registry.rollback}[operation]
    return invoke(project, scope, slug, body.version, expected_generation=body.expected_generation, actor=role)
