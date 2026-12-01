"""Reviewed automation definitions, controls and durable execution evidence."""

from copy import deepcopy
from datetime import UTC, datetime
import hmac
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import Field, StrictBool, StrictFloat, StrictInt, StrictStr

from automation.actions import ACTIONS, INFERENCE_ACTIONS, TEMPLATES, plan_digest
from automation.state import AutomationError
from automation.triggers import describe, instant, interpret, next_occurrence, stamp, validate_trigger
from backend.conversations import RunID
from backend.schemas import Input, Project, Short
from security.ingress import administrator, writer

router = APIRouter(prefix="/api/projects/{project}/automations", dependencies=[Depends(writer)])
controls = APIRouter(prefix="/api/automations", dependencies=[Depends(administrator)])
StepID = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,39}$")]
_HASH = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class Condition(Input):
    step: StepID
    field: Annotated[str, Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,49}$")]
    equals: StrictBool | StrictInt | StrictFloat | Annotated[StrictStr, Field(max_length=240)] | None


class Step(Input):
    id: StepID
    action: Annotated[str, Field(pattern=r"^[a-z][a-z_.]{0,59}$")]
    arguments: dict = Field(default_factory=dict, max_length=24)
    when: Condition | None = None


class Budget(Input):
    max_tokens: Annotated[int, Field(strict=True, ge=0, le=58000)] = 4000
    timeout_seconds: Annotated[int, Field(strict=True, ge=1, le=240)] = 45
    max_steps: Annotated[int, Field(strict=True, ge=1, le=8)] = 6
    max_cost_usd: Annotated[int, Field(strict=True, ge=0, le=0)] = 0
    max_attempts: Annotated[int, Field(strict=True, ge=1, le=3)] = 2


class Definition(Input):
    title: Short
    trigger: dict = Field(max_length=8)
    steps: list[Step] = Field(min_length=1, max_length=8)
    budget: Budget = Field(default_factory=Budget)
    misfire: Literal["skip", "latest"] = "skip"
    expires_at: Annotated[str, Field(max_length=40)] | None = None


class Activation(Input):
    definition: Definition
    approval: _HASH


class Interpretation(Input):
    instruction: Annotated[str, Field(min_length=1, max_length=4800)]
    timezone: Annotated[str, Field(min_length=1, max_length=64)] = "UTC"


class Switch(Input):
    enabled: StrictBool


class Manual(Input):
    idempotency_key: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{5,79}$")] | None = None


def now():
    return datetime.now(UTC)


def state(request):
    return request.app.state.automation_store


def _compile(actions, project, value, at, *, starting=True):
    trigger = validate_trigger(value.trigger)
    if trigger["kind"] == "interval" and trigger["seconds"] < 30:
        raise AutomationError("invalid_schedule", "Use a recurring interval of at least 30 seconds")
    expires = instant(value.expires_at) if value.expires_at else None
    due = next_occurrence(trigger, at)
    if starting and ((expires and (expires <= at or due and expires <= due))
                     or trigger["kind"] != "event" and due is None):
        raise AutomationError("invalid_schedule", "Choose an occurrence before expiry and after the current time")
    budget = value.budget.model_dump()
    if len(value.steps) > budget["max_steps"] or not value.title.strip() or "\0" in value.title:
        raise AutomationError("invalid_schedule", "Provide a title and keep the plan within its step budget")
    visited, compiled, grants = set(), [], []
    inference = 0
    for step in value.steps:
        if step.id in visited or step.when and step.when.step not in visited:
            raise AutomationError("invalid_plan", "Step IDs must be distinct and conditions must reference earlier steps")
        grant = actions.review(project, step.action, step.arguments, visited)
        if step.action in INFERENCE_ACTIONS:
            inference += 1
            if inference > 1 or budget["max_tokens"] < 256:
                raise AutomationError("budget_denied", "Use at most one inference step with at least 256 tokens")
        grants.append(grant)
        fields = step.model_dump()
        if fields["when"] is None:
            fields.pop("when")
        compiled.append(dict(fields, scope=grant, replay_safe=ACTIONS[step.action]["replay_safe"]))
        visited.add(step.id)
    clean = {"title": value.title.strip(), "trigger": trigger, "steps": compiled, "budget": budget,
             "misfire": value.misfire, "expires_at": stamp(expires) if expires else None, "grants": grants}
    return clean


def _definition(spec):
    return {key: spec[key] for key in ("title", "trigger", "budget", "misfire", "expires_at")} | {
        "steps": [{key: step[key] for key in ("id", "action", "arguments", "when") if key in step}
                  for step in spec["steps"]],
    }


def _suggestion(text):
    lowered = text.casefold()
    if any(word in lowered for word in ("improv", "examine your recent failures", "שיפור")):
        return "lab-improvement"
    if any(word in lowered for word in ("advisories", "dependency audit", "עדכוני אבטחה")):
        return "lab-dependency-advisories"
    if any(word in lowered for word in ("model releases", "new model releases", "השקות מודלים")):
        return "lab-model-discovery"
    if any(word in lowered for word in ("model evaluation", "benchmark models", "הערכת מודלים")):
        return "lab-model-evaluation"
    if any(word in lowered for word in ("code quality", "איכות קוד")):
        return "lab-code-quality"
    if any(word in lowered for word in ("github", "pull request", "open issues", "גיטהאב")):
        return "github"
    if any(word in lowered for word in ("logs", "לוג", "יומן", "deploy status", "metrics")):
        return "service-logs"
    if any(word in lowered for word in ("models", "מודלים")):
        return "model-catalog"
    if any(word in lowered for word in ("server", "host", "health", "שרת", "בריאות")):
        return "host-check"
    if any(word in lowered for word in ("repository", "source status", "קוד מקור", "מאגר קוד")):
        return "source-review"
    return "project-digest"


@router.get("")
def overview(request: Request, project: Project):
    repository = state(request)
    return {"enabled": repository.global_enabled(), "environment_disabled": request.app.state.automation_disabled,
            "items": repository.list(project), "runs": repository.runs(project),
            "notifications": repository.notifications(project), "templates": TEMPLATES, "actions": list(ACTIONS.values())}


@router.post("/interpret")
def preview_intent(request: Request, project: Project, value: Interpretation):
    request.app.state.store.conversations.project(project)
    draft = interpret(value.instruction, value.timezone, now())
    suggestion = _suggestion(draft["prompt"])
    if suggestion in {"github", "service-logs"}:
        kind, capability = ("github", "issues.list") if suggestion == "github" else ("infrastructure", "logs")
        eligible = [item["id"] for item in request.app.state.integrations.state.list(project)
                    if item["enabled"] and item["kind"] == kind]
        steps = [{"id": "source", "action": "integration.read", "arguments": {
            "integration": eligible[0] if len(eligible) == 1 else "", "capability": capability, "arguments": {},
            "confirm_no_cost": False,
        }}]
        if suggestion == "github" and any(word in draft["prompt"].casefold() for word in ("priorit", "עדיפ")):
            steps.append({"id": "priorities", "action": "model.summarize", "arguments": {
                "instruction": "Suggest priorities using only the approved issue receipts. Indicate uncertainties.",
                "include": ["source"],
            }})
    elif suggestion == "host-check" and any(word in draft["prompt"].casefold() for word in ("approved", "מאושר")):
        profiles = [item for item in request.app.state.integrations.state.list(project)
                    if item["enabled"] and item["kind"] == "infrastructure"
                    and "health" in item["config"]["operations"]]
        steps = [{"id": f"service_{index}", "action": "integration.read", "arguments": {
            "integration": item["id"], "capability": "health", "arguments": {},
            "confirm_no_cost": False,
        }} for index, item in enumerate(profiles[:6], 1)]
        if not steps:
            steps = [{"id": "service_1", "action": "integration.read", "arguments": {
                "integration": "", "capability": "health", "arguments": {},
                "confirm_no_cost": False,
            }}]
    else:
        steps = deepcopy(next(item["steps"] for item in TEMPLATES if item["id"] == suggestion))
    title = (draft["prompt"] or value.instruction).strip()[:150]
    return {"title": title, "description": draft["interpretation"], "trigger": draft["trigger"],
            "template": suggestion, "steps": steps}


@router.post("/review")
def review(request: Request, project: Project, value: Definition):
    request.app.state.store.conversations.project(project)
    compiled = _compile(request.app.state.automation_actions, project, value, now())
    return {"definition": _definition(compiled), "description": describe(compiled["trigger"]),
            "grants": compiled["grants"], "approval": plan_digest({"project": project, "spec": compiled})}


@router.post("", status_code=201)
async def activate(request: Request, project: Project, value: Activation, role: str = Depends(administrator)):
    at = now()
    request.app.state.store.conversations.project(project)
    compiled = _compile(request.app.state.automation_actions, project, value.definition, at, starting=False)
    expected = plan_digest({"project": project, "spec": compiled})
    if not hmac.compare_digest(value.approval, expected):
        raise AutomationError("approval_required", "Review and approve this exact workflow and scope")
    result = state(request).create(project, compiled, role, at)
    request.app.state.automations.wake()
    return result


@router.post("/{schedule_id}/state")
async def schedule_state(request: Request, project: Project, schedule_id: RunID, value: Switch):
    at = now()
    if value.enabled:
        administrator(request)
        saved = state(request).get(project, schedule_id)["spec"]
        current = _compile(request.app.state.automation_actions, project,
                           Definition.model_validate(_definition(saved)), at, starting=False)
        if saved != current:
            raise AutomationError("scope_changed", "Review the changed resource scope before continuing")
    row = state(request).set_enabled(project, schedule_id, value.enabled, request.state.role, at)
    request.app.state.automations.wake()
    return row


@router.post("/{schedule_id}/run", status_code=202)
async def manual(request: Request, project: Project, schedule_id: RunID, value: Manual):
    row = state(request).manual(project, schedule_id, now(), idempotency_key=value.idempotency_key)
    request.app.state.automations.wake()
    return row


@router.get("/runs/{run_id}")
def run_detail(request: Request, project: Project, run_id: RunID):
    return state(request).run(project, run_id)


@router.post("/runs/{run_id}/cancel")
async def cancel(request: Request, project: Project, run_id: RunID):
    row = state(request).cancel(project, run_id, request.state.role, now())
    request.app.state.automations.wake()
    return row


@router.post("/notifications/{notification_id}/ack")
def acknowledge(request: Request, project: Project, notification_id: RunID):
    return state(request).ack(project, notification_id, request.state.role, now())


@controls.post("/kill-switch")
async def kill_switch(request: Request, value: Switch):
    if value.enabled and request.app.state.automation_disabled:
        raise AutomationError("disabled", "The host disabled automation execution")
    state(request).set_global(value.enabled, request.state.role, now())
    request.app.state.automations.wake()
    return {"enabled": state(request).global_enabled()}
