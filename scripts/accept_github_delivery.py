"""Attended GitHub delivery qualification on one fresh, disposable branch of the designated repository."""

import argparse
import asyncio
from contextlib import asynccontextmanager, contextmanager
import fcntl
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess

import httpx

from backend.app import create_app
from execution.client import BrokerClient
from execution.protocol import ExecutionError
from integrations.github_api import GitHubProvider
from integrations.github_delivery import manifest
from integrations.net import NetworkDenied, NetworkUnavailable
from integrations.sdk import IntegrationError
from scripts.accept_github_delivery_remote import BASE, REPO, Remote, branch_name, check, review_hash
from scripts.validation_evidence import write_receipt

CREDENTIAL = "RELAY_ACCEPT_GITHUB_TOKEN"
PROFILE = "delivery-test"
JOB = "delivery.json"


def config(source):
    return {"repository": REPO, "base_branch": BASE, "write": True, "checkout_source": source}


def persist(directory, data):
    temp = directory / ("." + secrets.token_hex(12))
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf8") as f:
            json.dump(data, f, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, directory / JOB)
        dfd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    finally:
        temp.unlink(missing_ok=True)


@contextmanager
def locked(directory, *, new=False):
    check(directory is not None and directory.is_absolute() and directory.resolve() == directory, "private_state_path_required")
    if new:
        directory.mkdir(mode=0o700, exist_ok=False)
    info = directory.lstat()
    check(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077, "state_directory_not_private")
    if not new:
        marker = (directory / JOB).lstat()
        check(stat.S_ISREG(marker.st_mode) and marker.st_uid == os.getuid() and not marker.st_mode & 0o077,
              "job_file_not_private")
    fd = os.open(directory / ".lock", os.O_NOFOLLOW | os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


class ProvidedCredential:
    """The disposable instance obtains only the explicitly supplied qualification token."""
    def __init__(self, token):
        self.token = token

    def put(self, value):
        check(hmac.compare_digest(value, self.token), "unexpected_credential")
        return "qualification-token"

    def get(self, ref):
        check(ref == "qualification-token", "unexpected_credential_reference")
        return self.token

    def remove(self, ref):
        check(ref in (None, "qualification-token"), "unexpected_credential_reference")


async def api(client, method, path, body=None):
    response = await client.request(method, path, json=body)
    data = response.json()
    if response.is_error:
        raise IntegrationError(data.get("code", "relay_http_" + str(response.status_code)), "Relay request denied")
    return data


@asynccontextmanager
async def relay(job, directory, token):
    admin = secrets.token_urlsafe(36)
    env = {"DATA_DIR": str(directory / "relay"), "ADMIN_TOKEN": admin, "VIEWER_TOKEN": secrets.token_urlsafe(36),
           "OPERATOR_TOKEN": secrets.token_urlsafe(36), "MODEL_PROVIDER": "mock", "MODEL_ROUTES": "{}", "MODEL_FALLBACK": "",
           "RELAY_EXECUTION_SOCKET": job["socket"], "RELAY_AUTOMATIONS_DISABLED": "1"}
    app = create_app(env)
    async with app.router.lifespan_context(app):
        app.state.integrations.state.vault = ProvidedCredential(token)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://relay.invalid",
                                     headers={"Authorization": "Bearer " + admin}, trust_env=False) as client:
            project = job["project"]
            scope = "/api/projects/" + project + "/integrations"
            # A failed first attempt may leave an initialized project or profile.
            try:
                app.state.store.conversations.project(project)
            except KeyError:
                await api(client, "POST", "/api/projects", {"id": project, "title": "GitHub delivery qualification"})
            items = (await api(client, "GET", scope))["integrations"]
            existing = next((p for p in items if p["id"] == PROFILE), None)
            wanted = config(job["manifest"]["source"])
            if existing is None:
                existing = await api(client, "POST", scope, {"id": PROFILE, "kind": "github", "config": wanted})
            check(existing["kind"] == "github" and existing["config"] == wanted, "profile_changed")
            if not existing["has_credential"]:
                await api(client, "PUT", scope + "/" + PROFILE + "/credential", {"secret": token})
            if not existing["enabled"]:
                await api(client, "POST", scope + "/" + PROFILE + "/state", {"enabled": True})
            yield client, scope, app.state.integrations.state


def confirmation(job, action):
    fields = {"operation": action, "repository": REPO, "base": BASE, "branch": branch_name(job),
              "project": job["project"], "manifest": job["manifest"], "identity": job["identity"]}
    if action in {"draft", "cleanup"}:
        fields.update(head_sha=job["head_sha"], title=job["title"], body=job["body"])
    if action == "cleanup":
        fields["pull_number"] = job.get("pull", {}).get("id")
    return review_hash(fields)


def exposed(job):
    result = {"repository": REPO, "base": BASE, "branch": branch_name(job), "stage": job["stage"],
              "base_sha": job["pins"]["commit"], "tree": job["manifest"]["tree"],
              "project": job["project"], "source": job["manifest"]["source"], "pins": job["pins"],
              "changed_files": job["manifest"]["files"], "github_owner_id": job["identity"]["actor"],
              "draft_title": job["title"], "draft_body": job["body"]}
    if job.get("head_sha"):
        result["head_sha"] = job["head_sha"]
    if job.get("pull"):
        result["draft"] = job["pull"]
    if job["stage"] == "cleaned":
        result["cleanup_scope"] = "branch_and_draft" if job.get("pull") else "branch_only"
    next_action = {"prepared": "publish", "published": "draft", "drafted": "cleanup", "cleanup_submitted": "cleanup"}.get(job["stage"])
    if next_action:
        result.update(next_action=next_action, confirmation=confirmation(job, next_action))
    if job["stage"] == "published":
        result["branch_cleanup_confirmation"] = confirmation(job, "cleanup")
    return result


def validate_scope(args):
    check(args.project and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", args.project), "project_required")
    check(args.source and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", args.source), "source_required")
    pins = {}
    for name, length in (("commit", 40), ("candidate_id", 32), ("base_revision", 64), ("candidate_revision", 64)):
        value = getattr(args, name)
        check(value and re.fullmatch(r"[0-9a-f]{%d}" % length, value), "verified_pins_required")
        pins[name] = value
    return pins


async def prerequisites(args, token):
    missing = []
    if not shutil.which("git", path="/usr/bin:/bin"):
        missing.append("git_unavailable_for_leased_cleanup")
    if not token:
        missing.append("dedicated_github_credential_missing")
    socket = args.broker_socket
    if not socket or not Path(socket).is_absolute() or not Path(socket).is_socket():
        missing.append("adopted_checkout_broker_unavailable")
    else:
        path = Path(socket)
        owner = os.getuid()
        if (path != path.resolve() or path.lstat().st_uid != owner or path.parent.stat().st_uid != owner
                or path.parent.stat().st_mode & 0o077):
            missing.append("broker_socket_not_owner_private")
    try:
        validate_scope(args)
    except IntegrationError as error:
        missing.append(error.code)
    return {"status": "BLOCKED" if missing else "AVAILABLE", "repository": REPO, "base": BASE,
            "missing": missing, "github_writes": 0, "provider_effects_verified": False}


async def prepare(args, token):
    pins = validate_scope(args)
    branch = "accept-" + secrets.token_hex(12)
    broker = BrokerClient(args.broker_socket)
    export = await broker.call(args.project, "checkout.export_adopted", pins)
    proof, contents = manifest(GitHubProvider(config(args.source)), pins, branch, export)
    check(all(not f["path"].casefold().startswith("ops/run_inspector/") and f["path"].casefold() != "ops/run_inspector"
              for f in proof["files"]), "protected_paths_in_candidate")
    check(not any(token in body for body in contents.values()), "credential_in_candidate")
    remote = Remote(token)
    identity = await remote.identity()
    check(await remote.branch(BASE) == pins["commit"], "main_does_not_match_adopted_base")
    job = {"version": 1, "stage": "prepared", "socket": args.broker_socket, "project": args.project,
           "repository": REPO, "base": BASE, "branch": branch, "identity": identity, "pins": pins, "manifest": proof,
           "title": "Relay delivery acceptance " + branch, "body": "Temporary delivery qualification for "
           + pins["commit"] + " and reviewed tree " + proof["tree"] + ". Close after verification."}
    check(await remote.branch(branch_name(job)) is None, "fresh_branch_already_exists")
    return job


async def dispatch(client, scope, state, job, directory, phase, *, observe=False):
    original = job.get(phase + "_approval")
    if observe:
        check(original, "no_dispatch_to_reconcile")
        old = state.approval(job["project"], original)
        if old["status"] in {"completed", "denied", "expired", "invalidated"} or (old.get("error") or {}).get("dispatch") == "not_sent":
            return old
        check(old["status"] in {"uncertain", "interrupted"}, "no_uncertain_write_to_reconcile")
        endpoint, params = "/reconcile-delivery", {"receipt": original}
    elif phase == "publish":
        endpoint, params = "/prepare-delivery", {**job["pins"], "branch": job["branch"]}
    else:
        endpoint, params = "/prepare-delivery-draft", {"receipt": job["branch_proof"], "title": job["title"], "body": job["body"]}
    item = await api(client, "POST", scope + endpoint, {"integration": PROFILE, **params})
    if not observe:
        args = item["arguments"]
        if phase == "publish":
            check(args == job["manifest"], "prepared_manifest_changed")
        else:
            check(args == {"branch": job["branch"], "base_sha": job["pins"]["commit"], "head_sha": job["head_sha"],
                           "title": job["title"], "body": job["body"], "delivery_receipt": job["branch_proof"]},
                  "prepared_draft_changed")
        job[phase + "_approval"] = item["id"]
        job["stage"] = phase + "_submitted"
        persist(directory, job)
    decision = {"approve": True}
    if item["capability"] == "pull.create_pinned":
        decision["acknowledge_branch_race"] = True
    if item["status"] == "pending":
        return await api(client, "POST", scope + "/approvals/" + item["id"] + "/decision", decision)
    return item


async def run(args):
    token = os.environ.get(CREDENTIAL)
    if args.action in {"preflight", "prepare"}:
        if args.action == "prepare":
            check(args.state and args.state.is_absolute() and args.state.resolve() == args.state
                  and not os.path.lexists(args.state), "new_private_state_directory_required")
        report = await prerequisites(args, token)
        if report["missing"]:
            return report
        if args.action == "preflight" and not args.check_remote:
            return report
        job = await prepare(args, token)
        if args.action == "preflight":
            return {**report, "status": "READY", "trusted_adoption_verified": True, "github_identity_and_base_verified": True}
        with locked(args.state, new=True):
            persist(args.state, job)
        return {"status": "READY", **exposed(job)}
    with locked(args.state):
        job = json.loads((args.state / JOB).read_text())
        check(job.get("version") == 1 and job.get("repository") == REPO and job.get("base") == BASE, "invalid_job")
        branch_name(job)
        if args.action == "status":
            return {"status": "RECORDED", **exposed(job)}
        check(token, "dedicated_github_credential_missing")
        remote = Remote(token)
        if args.action == "cleanup":
            check(job["stage"] in {"published", "drafted", "cleanup_submitted"}, "cleanup_not_eligible")
            check(args.confirm == confirmation(job, "cleanup"), "exact_cleanup_confirmation_required")
            job["stage"] = "cleanup_submitted"
            persist(args.state, job)
            await remote.cleanup(job, lambda data: persist(args.state, data))
            job["stage"] = "cleaned"
            persist(args.state, job)
            return {"status": "VERIFIED", **exposed(job)}
        observe = args.action == "reconcile"
        if observe:
            check(job["stage"] in {"publish_submitted", "draft_submitted"}, "no_uncertain_write_to_reconcile")
            phase = job["stage"].split("_")[0]
        else:
            phase = args.action
            check(job["stage"] == {"publish": "prepared", "draft": "published"}[phase], "wrong_stage")
            check(args.confirm == confirmation(job, phase), "exact_dispatch_confirmation_required")
        check(await remote.identity() == job["identity"], "account_or_repository_changed")
        async with relay(job, args.state, token) as (client, scope, state):
            item = await dispatch(client, scope, state, job, args.state, phase, observe=observe)
            if item["status"] != "completed":
                result = {"status": "BLOCKED", "receipt_status": item["status"],
                          "reason": (item.get("error") or {}).get("code", item["status"]), **exposed(job)}
                if item["status"] in {"denied", "expired", "invalidated"} or (item.get("error") or {}).get("dispatch") == "not_sent":
                    job.pop(phase + "_approval", None)
                    job["stage"] = {"publish": "prepared", "draft": "published"}[phase]
                    persist(args.state, job)
                    result.update(exposed(job))
                return result
            value = item["result"]
            if phase == "publish":
                check(value["branch"] == job["branch"] and value["base_sha"] == job["pins"]["commit"]
                      and value["tree"] == job["manifest"]["tree"], "branch_receipt_mismatch")
                job.update(head_sha=value["head_sha"], branch_proof=item["id"])
                await remote.verify_branch(job)
                job["stage"] = "published"
            else:
                check(value["head_sha"] == job["head_sha"] and value["base_sha"] == job["pins"]["commit"], "draft_receipt_mismatch")
                job["pull"] = value
                await remote.pull(job)
                job["stage"] = "drafted"
            persist(args.state, job)
            return {"status": "VERIFIED", **exposed(job)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", nargs="?", default="preflight", choices=("preflight", "prepare", "publish", "draft", "reconcile", "cleanup", "status"))
    p.add_argument("--broker-socket")
    for name in ("project", "source", "commit", "candidate-id", "base-revision", "candidate-revision"):
        p.add_argument("--" + name)
    p.add_argument("--state", type=Path, help="New private absolute directory for prepare, same directory for subsequent stages")
    p.add_argument("--confirm", help="Exact review digest printed for this action")
    p.add_argument("--check-remote", action="store_true", help="Include actual read-only broker and GitHub preflight")
    p.add_argument("--output", type=Path, help="Fresh file for a sanitized outcome")
    args = p.parse_args()
    if args.output and os.path.lexists(args.output):
        p.error("Choose a fresh output filename")
    try:
        out = asyncio.run(run(args))
    except (IntegrationError, ExecutionError, NetworkDenied, NetworkUnavailable, OSError, ValueError,
            subprocess.TimeoutExpired, TimeoutError, KeyError) as exc:
        out = {"status": "BLOCKED", "reason": getattr(exc, "code", type(exc).__name__), "repository": REPO, "base": BASE}
    if args.output:
        write_receipt(args.output, out)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 2 if out["status"] == "BLOCKED" else 0


if __name__ == "__main__":
    raise SystemExit(main())
