"""Read-only consultation evidence from project-scoped, host-selected operations."""

import ast
import asyncio
import re

from backend.project_insights import project_sample
from execution.protocol import ExecutionError, SHA, source_path


DIAGNOSTIC_SKILLS = frozenset({"security-engineering", "performance-engineering", "devops-deployment"})
MAX_SOURCE_FILES = 3


def _revision(value, *, optional=False):
    if optional and value is None:
        return None
    if not isinstance(value, str) or not SHA.fullmatch(value):
        raise ExecutionError("invalid_receipt", "Missing version in diagnostic evidence")
    return value


def _python_leads(content):
    """Static review leads with line numbers. Never return code, string values or executable actions."""
    try:
        tree = ast.parse(content)
    except (ValueError, SyntaxError, RecursionError):
        return None
    leads = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Name) and node.func.id in {"eval", "exec"}:
            leads.append({"line": node.lineno, "review": "dynamic_code_execution"})
        elif isinstance(node.func, ast.Attribute) and node.func.attr in {
            "Popen", "run", "call", "check_call", "check_output"
        } and any(k.arg == "shell" and isinstance(k.value, ast.Constant) and k.value.value is True
                  for k in node.keywords):
            leads.append({"line": node.lineno, "review": "shell_execution"})
    return leads[:8]


async def _security(broker, project):
    inventory = await broker.call(project, "repository.inspect", {})
    revision = _revision(inventory.get("base"))
    rows = inventory.get("files")
    if not isinstance(rows, list):
        raise ExecutionError("invalid_receipt", "Missing repository inventory")
    paths = [source_path(row["path"]) for row in rows]
    reviewable = sorted(path for path in paths if path.endswith((".py", ".js", ".mjs", ".ts")))
    reviewed = []
    for path in reviewable[:MAX_SOURCE_FILES]:
        response = await broker.call(project, "repository.explore", {
            "base": revision, "edits": [], "path": path, "kind": "read", "offset": 0})
        if response.get("path") != path or response.get("candidate_revision") != revision:
            raise ExecutionError("conflict", "Source changed during the security review")
        content = response.get("content")
        if not isinstance(content, str) or len(content) > 4000:
            raise ExecutionError("invalid_receipt", "Invalid source excerpt")
        leads = None
        if response.get("next_offset") is None:
            if path.endswith(".py"):
                leads = _python_leads(content)
            else:
                # This lexical signal can also occur in comments or inert strings.
                leads = [{"line": n, "review": "html_assignment_text"}
                         for n, line in enumerate(content.splitlines(), 1)
                         if re.search(r"\.(?:innerHTML|outerHTML)\s*=(?!=)", line)][:8]
        reviewed.append({"path": path, "complete": leads is not None, "leads": leads or []})
    return {"source": "repository.inspect + repository.explore", "revision": revision,
            "visible_files": len(paths), "eligible_files": len(reviewable), "files": reviewed,
            "scope": "Up to three complete broker-visible files. Python dynamic execution calls and JS/TS HTML assignment text. "
                     "A lead requires review of data flow. Other files, authorization and runtime behavior are untested."}


def _failure(code):
    # A transport message may contain source text, credentials or an untrusted destination.
    known = {"broker_unavailable", "policy_denied", "scope_denied", "capability_denied", "invalid_receipt",
             "conflict", "timeout", "sandbox_unavailable", "invalid_path"}
    return {"status": "unavailable", "reason": code if code in known else "diagnostic_failed"}


async def _deployment(broker, project):
    summary = {}
    for operation in ("environment.inspect", "application.status"):
        try:
            data = await broker.call(project, operation, {})
            if operation == "environment.inspect":
                profile = data.get("profile")
                if (data.get("status") not in ("supported", "unsupported")
                        or profile is not None and (not isinstance(profile, str) or not re.fullmatch(r"[a-z0-9-]{1,40}", profile))):
                    raise ExecutionError("invalid_receipt", "Invalid environment profile")
                summary[operation] = {"profile": profile, "status": data["status"], "revision": _revision(data.get("revision")),
                                      "lock_id": _revision(data.get("lock_id")), "dependencies_approved": data.get("approved") is True}
            else:
                if data.get("status") not in ("stopped", "running") or data.get("health") not in ("stopped", "ready", "unavailable"):
                    raise ExecutionError("invalid_receipt", "Invalid managed application status")
                summary[operation] = {"revision": _revision(data.get("revision"), optional=True),
                                      "status": data["status"], "health": data["health"]}
        except ExecutionError as error:
            summary[operation] = _failure(error.code)
    return {"observations": summary, "scope": "Read-only readiness snapshot. Rollout, recovery and restoration were not exercised."}


async def diagnostic_evidence(slug, *, project, broker, store, experiment=False):
    if type(experiment) is not bool or experiment and slug != "performance-engineering":
        raise ValueError("Only a performance consultation can request the synthetic experiment")
    if slug not in DIAGNOSTIC_SKILLS:
        raise ValueError("Unsupported diagnostic skill")
    if slug == "performance-engineering":
        evidence = {"source": "project.insights", "sample": project_sample(store, project),
                    "scope": "Recent heterogeneous project runs. Project-level before/after latency, peak memory and time to verified delivery are unknown."}
        if experiment:
            from backend.performance_experiment import compare_recent_runs
            evidence["experiment"] = await compare_recent_runs()
        return evidence
    store.conversations.project(project)
    if broker is None:
        return _failure("broker_unavailable")
    try:
        async with asyncio.timeout(8):
            if slug == "devops-deployment":
                return await _deployment(broker, project)
            return await _security(broker, project)
    except TimeoutError:
        return _failure("timeout")
    except ExecutionError as error:
        return _failure(error.code)
