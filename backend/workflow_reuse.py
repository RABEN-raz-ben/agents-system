"""Recover reusable steps from a prior successful project workflow for fresh operator review."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import Field

from automation.actions import plan_digest
from automation.state import AutomationError
from backend.automations import Definition, _compile, _definition, now
from backend.conversations import RunID
from backend.schemas import Input, Project, Short
from security.ingress import administrator


router = APIRouter(prefix="/api/projects/{project}/automations")
REUSABLE = frozenset({"project.summary", "host.health", "models.catalog", "project.source_status",
                      "project.changes", "project.test_failures", "skill.run", "github.new_issues",
                      "research.topic", "integration.read"})


class Reuse(Input):
    title: Short
    trigger: Annotated[dict, Field(max_length=8)]


@router.post("/runs/{run_id}/reuse")
def from_completed_run(request: Request, project: Project, run_id: RunID, body: Reuse,
                       role: str = Depends(administrator)):
    database = request.app.state.store
    state = request.app.state.automation_store
    with database._lock:
        run = state.run(project, run_id)
        schedule = state.get(project, run["schedule_id"])
        original = schedule["spec"]
        if run["status"] != "completed" or len(run["steps"]) != len(original["steps"]):
            raise AutomationError("conflict", "A fully completed workflow is required")
        for step, observed in zip(original["steps"], run["steps"], strict=True):
            if step["action"] not in REUSABLE:
                raise AutomationError("capability_denied", "This workflow contains an action outside the reusable read profile")
            if (observed["id"] != step["id"] or observed["status"] != "completed" or observed["error"] is not None
                    or not isinstance(observed["result"], dict) or not observed["finished_at"]):
                raise AutomationError("conflict", "Every reused step requires a successful execution receipt")
        definition = _definition(original)
        definition.update(title=body.title, trigger=body.trigger)
        compiled = _compile(request.app.state.automation_actions, project, Definition.model_validate(definition), now())
        if compiled["grants"] != original["grants"]:
            raise AutomationError("scope_changed", "The reviewed target or capability has changed")
        provenance = {"run_id": run_id, "schedule_id": schedule["id"], "plan_sha256": plan_digest(original)}
        database.audit(role, "automation.derive", {"project": project, **provenance})
        return {"status": "draft", "source": provenance, "definition": _definition(compiled)}
