"""Project-scoped recipes submit one normal task. Run this module for a loopback trigger."""

import argparse
import os
import re
import sys
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field

from backend.schemas import Confirm, Input, Project, Short
from memory.store import text_field
from orchestration.planning import plan
from scripts.config import load_env
from security.ingress import administrator, writer


RecipeID = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
RECIPE_PAYLOAD_VERSION = 1
router = APIRouter(prefix="/api/projects/{project}/recipes", dependencies=[Depends(writer)])


class Recipe(Input):
    title: Short
    prompt: Annotated[str, Field(min_length=1, max_length=4000)]
    workers: list[Short] | None = Field(default=None, min_length=1, max_length=3)


def record(row):
    # Apply the same schema to restored data before showing or executing it.
    content = row["content"]
    if not isinstance(content, dict) or set(content) - {"version"} != {"prompt", "workers"}:
        raise ValueError("Invalid stored recipe")
    version = content.get("version", RECIPE_PAYLOAD_VERSION)
    if type(version) is not int or version != RECIPE_PAYLOAD_VERSION:
        raise ValueError("Unsupported recipe version")
    fields = Recipe(title=row["title"], prompt=content["prompt"], workers=content["workers"])
    return {"id": row["id"], **fields.model_dump()}


def save(request, project, value, recipe_id=None):
    engine = request.app.state.engine
    text_field(value.prompt, "prompt", 16000)
    plan(value.prompt, value.workers, engine.registry, engine.limits)
    payload = {"version": RECIPE_PAYLOAD_VERSION, **value.model_dump(exclude={"title"})}
    row = request.app.state.store.save_recipe(project, value.title.strip(), payload, request.state.role, recipe_id)
    return record(row)


@router.get("")
def list_recipes(request: Request, project: Project):
    return [record(row) for row in request.app.state.store.recipes(project)]


@router.post("", status_code=201)
def create(request: Request, project: Project, value: Recipe):
    return save(request, project, value)


@router.put("/{recipe_id}")
def update(request: Request, project: Project, recipe_id: RecipeID, value: Recipe):
    return save(request, project, value, recipe_id)


@router.post("/{recipe_id}/delete", dependencies=[Depends(administrator)])
def remove(request: Request, project: Project, recipe_id: RecipeID, value: Confirm):
    if value.confirm_id != recipe_id:
        raise HTTPException(409, "Confirmation must match the displayed recipe")
    request.app.state.store.delete_recipe(project, recipe_id, request.state.role)
    return {"deleted": recipe_id}


@router.post("/{recipe_id}/run", status_code=202)
async def run(request: Request, project: Project, recipe_id: RecipeID):
    store = request.app.state.store
    recipe = record(store.recipe(project, recipe_id))
    task = await request.app.state.engine.submit(recipe["prompt"], project=project, workers=recipe["workers"],
                                                 actor=request.state.role, recipe_id=recipe_id)
    return {"id": task}


def trigger(project, recipe_id, operator_key, *, transport=None):
    """A single loopback submission for cron. Never follow redirects or proxy the bearer key."""
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", project):
        raise ValueError("Invalid project identifier")
    if not re.fullmatch(r"[0-9a-f]{32}", recipe_id):
        raise ValueError("Invalid recipe identifier")
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", operator_key):
        raise ValueError("Set OPERATOR_TOKEN for this local installation")
    url = f"http://127.0.0.1:8780/api/projects/{project}/recipes/{recipe_id}/run"
    with httpx.Client(trust_env=False, follow_redirects=False, timeout=15, transport=transport) as client:
        response = client.post(url, headers={"Authorization": "Bearer " + operator_key})
        if response.status_code != 202:
            raise ValueError(f"Local recipe submission returned HTTP {response.status_code}")
        data = response.json()
        task = data.get("id") if isinstance(data, dict) else None
        if not isinstance(task, str) or not re.fullmatch(r"[0-9a-f]{32}", task):
            raise ValueError("Invalid local task response")
    return task


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project")
    parser.add_argument("recipe_id")
    args = parser.parse_args()
    load_env()
    try:
        print(trigger(args.project, args.recipe_id, os.environ.get("OPERATOR_TOKEN", "")))
        return 0
    except (ValueError, httpx.HTTPError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
