"""Exact-repository observations and leased cleanup for the temporary delivery acceptance."""

import asyncio
import base64
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import quote, urlencode

from integrations.adapter_support import json_response, request_json
from integrations.net import PublicHTTP
from integrations.sdk import IntegrationError

REPO = "RABEN-raz-ben/agents-system"
BASE = "main"
API = "https://api.github.com/repos/" + REPO
TEST_SUFFIX = re.compile(r"accept-[0-9a-f]{24}")
SHA = re.compile(r"[0-9a-f]{40}")


def check(value, code):
    if not value:
        raise IntegrationError(code, code)


def object_field(obj, key):
    value = obj.get(key)
    return value if isinstance(value, dict) else {}


def review_hash(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def branch_name(job):
    suffix = job["branch"]
    check(isinstance(suffix, str) and TEST_SUFFIX.fullmatch(suffix), "invalid_temporary_branch")
    return "relay/" + suffix


class Remote:
    def __init__(self, token, transport=None):
        self.token = token
        self.transport = transport or PublicHTTP()

    async def request(self, method, url, body=None, *, missing=False, many=False):
        headers = {"Authorization": "Bearer " + self.token, "Accept": "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2026-03-10"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        response = await self.transport.request(method, url, allowed_hosts=("api.github.com",), headers=headers,
                                               body=request_json(body) if body is not None else None,
                                               max_bytes=131072, timeout=12)
        if missing and response.status == 404:
            return None
        check(200 <= response.status < 300, "github_http_" + str(response.status))
        data = json_response(response)
        check(isinstance(data, list if many else dict), "invalid_github_record")
        return data

    async def identity(self):
        actor = await self.request("GET", "https://api.github.com/user")
        repo = await self.request("GET", API)
        check(str(repo.get("full_name", "")).casefold() == REPO.casefold() and repo.get("default_branch") == BASE,
              "wrong_repository_or_base")
        check(type(actor.get("id")) is int and actor["id"] > 0 and type(repo.get("id")) is int and repo["id"] > 0,
              "unconfirmed_github_identity")
        # A permission bit is a prerequisite, never evidence that branch rules allow a write.
        check(object_field(repo, "permissions").get("push") is True, "repository_write_permission_unconfirmed")
        return {"actor": actor["id"], "github_repository_id": repo["id"]}

    async def branch(self, name):
        row = await self.request("GET", API + "/branches/" + quote(name, safe=""), missing=True)
        if row is None:
            return None
        oid = object_field(row, "commit").get("sha")
        check(row.get("name") == name and isinstance(oid, str) and SHA.fullmatch(oid), "unconfirmed_branch")
        return oid

    async def pull(self, job, *, allow_closed=False):
        number = job["pull"]["id"]
        check(type(number) is int and 0 < number < 2**32, "invalid_draft_number")
        p = await self.request("GET", API + "/pulls/" + str(number))
        check(p.get("number") == number and object_field(p, "user").get("id") == job["identity"]["actor"]
              and p.get("title") == job["title"] and (p.get("body") or "") == job["body"] and p.get("draft") is True
              and p.get("merged") is False and not p.get("merged_at")
              and p.get("state") in (("open", "closed") if allow_closed else ("open",)), "draft_identity_changed")
        for key, ref, sha in (("head", branch_name(job), job["head_sha"]), ("base", BASE, job["pins"]["commit"])):
            part = object_field(p, key)
            remote = object_field(part, "repo")
            check(part.get("ref") == ref and part.get("sha") == sha and remote.get("id") == job["identity"]["github_repository_id"]
                  and str(remote.get("full_name", "")).casefold() == REPO.casefold(), "draft_refs_changed")
        return p["state"]

    async def verify_branch(self, job):
        ref = branch_name(job)
        check(await self.branch(ref) == job["head_sha"], "temporary_branch_moved")
        data = await self.request("GET", API + "/git/commits/" + job["head_sha"])
        parents = data.get("parents")
        check(data.get("sha") == job["head_sha"] and object_field(data, "tree").get("sha") == job["manifest"]["tree"]
              and isinstance(parents, list) and len(parents) == 1 and isinstance(parents[0], dict)
              and parents[0].get("sha") == job["pins"]["commit"]
              and data.get("message") == "Relay verified change " + job["pins"]["candidate_id"], "delivery_commit_changed")

    async def cleanup(self, job, save, *, lease_delete=None):
        # Persist BEFORE each mutation. On interruption a restart observes the external
        # state and requires a fresh explicit confirmation before another cleanup attempt.
        check(await self.identity() == job["identity"], "account_or_repository_changed")
        if not job.get("pull"):
            check(not job.get("draft_approval"), "draft_write_requires_reconciliation_first")
            query = urlencode({"head": REPO.split("/")[0] + ":" + branch_name(job), "state": "open", "per_page": 1})
            check(not await self.request("GET", API + "/pulls?" + query, many=True), "open_draft_on_temporary_branch")
            if await self.branch(branch_name(job)) is None and job.get("deletion_started"):
                return
            check(not job.get("deletion_started"), "uncertain_deletion_needs_owner_review")
            await self.verify_branch(job)
            job["deletion_started"] = True
            save(job)
            await asyncio.to_thread(lease_delete or delete_with_lease, job, self.token)
            check(await self.branch(branch_name(job)) is None, "branch_deletion_unconfirmed")
            return
        observed = await self.branch(branch_name(job))
        if observed is None and job.get("deletion_started") and job.get("closed_verified"):
            check(await self.pull(job, allow_closed=True) == "closed", "draft_was_reopened")
            return
        check(not job.get("deletion_started"), "uncertain_deletion_needs_owner_review")
        await self.verify_branch(job)
        state = await self.pull(job, allow_closed=True)
        check(state != "closed" or job.get("close_started"), "draft_already_closed_by_another_actor")
        if state == "open":
            check(not job.get("close_started"), "uncertain_closure_needs_owner_review")
            job["close_started"] = True
            save(job)
            await self.request("PATCH", API + "/pulls/" + str(job["pull"]["id"]), {"state": "closed"})
        check(await self.pull(job, allow_closed=True) == "closed", "draft_closure_unconfirmed")
        job["closed_verified"] = True
        save(job)
        await self.verify_branch(job)
        job["deletion_started"] = True
        save(job)
        remove = lease_delete or delete_with_lease
        await asyncio.to_thread(remove, job, self.token)
        check(await self.branch(branch_name(job)) is None, "branch_deletion_unconfirmed")
        check(await self.pull(job, allow_closed=True) == "closed", "draft_closure_unconfirmed")


def delete_with_lease(job, token):
    ref = "refs/heads/" + branch_name(job)
    sha = job["head_sha"]
    check(isinstance(sha, str) and SHA.fullmatch(sha), "invalid_expected_head")
    git = shutil.which("git", path="/usr/bin:/bin")
    check(git, "git_unavailable_for_leased_cleanup")
    with TemporaryDirectory(prefix="relay-lease-") as tmp:
        env = {"PATH": "/usr/bin:/bin", "HOME": tmp, "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": "https",
               "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.https://github.com/" + REPO + ".git.extraheader",
               "GIT_CONFIG_VALUE_0": "Authorization: Basic " + base64.b64encode(("x-access-token:" + token).encode()).decode()}
        root = Path(tmp) / "empty.git"
        common = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
                  "timeout": 25, "env": env, "cwd": tmp, "check": False}
        init = subprocess.run([git, "init", "--bare", "--template=", str(root)], **common)
        check(init.returncode == 0, "cleanup_git_initialization_failed")
        result = subprocess.run([git, "--git-dir", str(root), "-c", "credential.helper=", "-c",
                                 "core.hooksPath=/dev/null", "-c", "http.followRedirects=false",
                                 "push", "--porcelain", "--force-with-lease=" + ref + ":" + sha,
                                 "https://github.com/" + REPO + ".git", ":" + ref], **common)
        check(result.returncode == 0, "leased_deletion_unconfirmed")
