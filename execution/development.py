"""Named, revision-bound development actions executed by the private broker."""

import json
import re
import time
from typing import Annotated, Literal

from pydantic import Field

from . import development_profiles as profiles
from .browser import BrowserCheck
from .delivery import _zip
from .development_lock import resolve
from .protocol import ExecutionError, Strict, digest, fingerprint
from .repository_checks import _COUNTS, _SUMMARY


POLICY_VERSION = "development-v1"
Pin = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class EnvironmentPins(Strict):
    revision: Pin
    lock_id: Pin


class EnvironmentRun(EnvironmentPins):
    action: Literal["build", "test", "lint", "serve"]
    expect_text: Annotated[str, Field(min_length=1, max_length=120)] | None = None


def _id(parts):
    return digest(json.dumps(parts, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode())


def _image(sandbox):
    image = getattr(sandbox, "image", None)
    return image if isinstance(image, str) and re.fullmatch(r"sha256:[a-f0-9]{64}", image) else None


def inspect(files, cache, sandbox):
    plan = profiles.detect(files)
    packages = []
    approved = False
    diagnostics = list(plan["diagnostics"])
    image = _image(sandbox)
    # Bind even inert edits to a lockfile. An ordinary source change only invalidates
    # the source revision; it can reuse approval for precisely the same dependency inputs.
    manifests = {p: v for p, v in files.items() if p.rsplit("/", 1)[-1] in {
        "requirements.txt", "requirements.lock", "pyproject.toml", "package.json", "package-lock.json",
        "tsconfig.json"}}
    try:
        packages = resolve(files)
    except ExecutionError as error:
        diagnostics.append(error.code)
        plan = dict(plan, status="unsupported", actions=[])
    lock = _id([POLICY_VERSION, plan["profile"], fingerprint(manifests), packages])
    revision = _id([POLICY_VERSION, fingerprint(files), image, lock])
    request = None
    if plan["status"] == "supported":
        try:
            cache.bundle(lock, packages)
            approved = True
        except ExecutionError as error:
            if error.code == "approval_required":
                diagnostics.append("authorization_required")
                request = {"operation": "environment.acquire", "arguments": {"lock_id": lock, "revision": revision}}
            else:
                diagnostics.append(error.code)
                plan = dict(plan, status="unsupported", actions=[])
    return {**plan, "policy": POLICY_VERSION, "revision": revision, "lock_id": lock, "packages": packages,
            "image_id": image, "approved": approved, "diagnostics": sorted(set(diagnostics)),
            "authorization_request": request}


def agent_summary(plan):
    keys = ("profile", "status", "diagnostics", "approved", "lock_id", "revision", "authorization_request")
    return {**{k: plan[k] for k in keys}, "packages": [{k: row[k] for k in ("name", "version")}
                                                       for row in plan["packages"]]}


def selected_wheels(files, cache, sandbox, legacy, *, inspection=None):
    if "requirements.lock" not in files:
        return legacy.wheels()
    plan = inspection if inspection is not None else inspect(files, cache, sandbox)
    if inspection is not None and not plan["approved"]:
        return {}  # The read-only inspection can still show how to request approval.
    if plan["status"] != "supported":
        raise ExecutionError("unsupported_environment", "Review the project's lock and environment diagnostics")
    return cache.bundle(plan["lock_id"], plan["packages"])


class LockedDependencies:
    """Read-only view for the existing broker verifier when the project has an explicit lock."""

    def __init__(self, workspace, cache, sandbox, legacy):
        self.workspace, self.cache, self.sandbox, self.legacy = workspace, cache, sandbox, legacy

    def wheels(self):
        return selected_wheels(self.workspace.snapshot(), self.cache, self.sandbox, self.legacy)


def _test_counts(result, argv):
    counts = {k: 0 for k in ("run", *_COUNTS.values())}
    if argv[0] == "python":
        match = _SUMMARY.search(result.stderr[-4096:])
        if match is None:
            return counts, False
        counts["run"] = int(match[1])
        seen = set()
        for field in match[3].split(", ") if match[3] else ():
            label, _, amount = field.partition("=")
            if label not in _COUNTS or label in seen or not re.fullmatch(r"[0-9]{1,7}", amount):
                return counts, False
            seen.add(label)
            counts[_COUNTS[label]] = int(amount)
        ok = match[2] == "OK" and not any(counts[k] for k in _COUNTS.values())
    else:
        # Node's built-in TAP reporter concludes with exactly one count per category.
        text = result.stdout[-4096:]
        fields = {}
        for label in ("tests", "pass", "fail", "cancelled", "skipped", "todo"):
            values = re.findall(rf"^# {label} ([0-9]{{1,7}})$", text, re.M)
            if len(values) != 1:
                return counts, False
            fields[label] = int(values[0])
        counts.update(run=fields["tests"], failures=fields["fail"], errors=fields["cancelled"],
                      skipped=fields["skipped"] + fields["todo"])
        ok = fields["tests"] == fields["pass"] and not any(fields[k] for k in ("fail", "cancelled", "skipped", "todo"))
    return counts, ok and result.exit_code == 0 and counts["run"] > 0


def _diagnostic(result, packages):
    if getattr(result, "failure_stage", None) == "dependency_install":
        return "dependency_install_failed"
    missing = re.search(r"^ModuleNotFoundError: No module named '([A-Za-z][A-Za-z0-9_]{0,63})'$",
                        result.stderr[-4096:], re.M)
    if missing:
        # Only catalog-reviewed names can be displayed. Treat project output as untrusted.
        return "review_declared_dependency" if any(r["name"] == missing[1] for r in packages) else "undeclared_dependency"
    return "command_failed"


def _run(broker, files, cache, plan, request, cancel):
    action = request.action
    if action not in plan["actions"] or request.expect_text is not None and action != "serve":
        raise ExecutionError("capability_denied", "Select an action supported by this environment")
    if not plan["image_id"]:
        raise ExecutionError("sandbox_unavailable", "Development execution requires a pinned image")
    wheels = cache.bundle(plan["lock_id"], plan["packages"]) or None
    receipt = {k: plan[k] for k in ("profile", "revision", "lock_id", "image_id", "policy")}
    receipt.update(action=action, steps=[], ok=False)
    if action == "serve":
        kind, entry = profiles.server(files, plan["profile"])
        assertions = [] if request.expect_text is None else [
            {"type": "expect_text", "selector": "body", "text": request.expect_text}]
        check = BrowserCheck(server=kind, entry=entry, actions=assertions)
        browser, _ = broker.browser(broker.sandbox, files, check, wheels=wheels, cancel=cancel)
        browser.pop("backend_log_excerpt", None)
        receipt.update(browser=browser, ok=browser["passed"])
        return receipt
    deadline = time.monotonic() + 55
    for argv in profiles.commands(files, plan["profile"], action):
        timeout = min(22, int(deadline - time.monotonic()))
        if timeout < 1:
            raise ExecutionError("sandbox_timeout", "Development action exhausted its time budget")
        result = broker.sandbox.run_development(files, argv, timeout=timeout, cancel=cancel,
                                                wheels=wheels if argv[0] == "python" else None)
        step = {"argv": list(argv), "exit_code": result.exit_code, "duration_ms": result.duration_ms}
        receipt["steps"].append(step)
        ok = result.exit_code == 0
        if action == "test":
            counts, ok = _test_counts(result, argv)
            total = receipt.setdefault("tests", dict.fromkeys(counts, 0))
            for key in counts:
                total[key] += counts[key]
        if not ok:
            step["diagnostic"] = _diagnostic(result, plan["packages"]) if result.exit_code else "incomplete_tests"
            return receipt
    receipt["ok"] = bool(receipt["steps"])
    return receipt


def dispatch(broker, project, workspace, cache, op, args, cancel):
    files = workspace.snapshot()
    plan = inspect(files, cache, broker.sandbox)
    if op == "environment.inspect" and not args:
        return plan
    if op not in {"environment.acquire", "environment.run"}:
        raise ExecutionError("invalid_arguments", "Unknown development action or unexpected arguments")
    request = (EnvironmentRun if op == "environment.run" else EnvironmentPins).model_validate(args)
    if (plan["lock_id"], plan["revision"]) != (request.lock_id, request.revision):
        raise ExecutionError("conflict", "The source, lock or configured environment has changed")
    if plan["status"] != "supported":
        raise ExecutionError("unsupported_environment", "Inspect the development diagnostics before continuing")
    if op == "environment.acquire":
        if not plan["packages"]:
            raise ExecutionError("invalid_dependency", "This profile requires no registry packages")
        result = dict(cache.acquire(request.lock_id, plan["packages"]), approved=True, revision=request.revision)
    else:
        result = _run(broker, files, cache, plan, request, cancel)
    if cancel is not None and cancel.is_set():
        raise ExecutionError("cancelled", "The development request was cancelled")
    if fingerprint(files) != fingerprint(workspace.snapshot()):
        raise ExecutionError("conflict", "The project changed during the development operation")
    if result.get("ok") and result.get("action") == "build":
        if broker.delivery:
            delivery = broker.delivery.publish(project, files, entry=None)
            result["delivery"] = delivery
            size, checksum = delivery["bytes"], delivery["sha256"]
        else:
            archive = _zip(files)
            size, checksum = len(archive), digest(archive)
        result["artifact"] = {"kind": "source-zip", "files": len(files), "sha256": checksum, "bytes": size}
    return result
