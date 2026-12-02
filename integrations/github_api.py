"""Repository-bound GitHub REST reads and explicitly reviewed mutations."""

from __future__ import annotations

import base64
import binascii
import re
from urllib.parse import quote, urlencode

from . import github_delivery
from .adapter_support import (
    clean_text, config_fields, http_request, json_response, list_schema, object_schema, request_json,
    require_config, text_schema,
)
from .sdk import Capability, IntegrationError, WriteNotSent, validate_value


_API_HOST = "api.github.com"
_API_VERSION = "2026-03-10"
_ROUTES = {
    "repo.info": ("GET", ""),
    "contents.read": ("GET", "/contents/{path}"),
    "issues.list": ("GET", "/issues?state=open&per_page=10"),
    "branches.list": ("GET", "/branches?per_page=10"),
    "branch.inspect": ("GET", "/branches/{name}"),
    "compare.inspect": ("GET", "/compare/{base}...{head}"),
    "issue.inspect": ("GET", "/issues/{number}"),
    "pulls.list": ("GET", "/pulls?state=open&per_page=10"),
    "pulls.files": ("GET", "/pulls/{number}/files?per_page=10"),
    "branch.create": ("POST", "/git/refs"),
    "issue.comment": ("POST", "/issues/{number}/comments"),
    "pull.create": ("POST", "/pulls"),
    "pull.create_pinned": ("POST", "/pulls"),
    "pull.review": ("POST", "/pulls/{number}/reviews"),
}
_REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}")
_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}(?:/[A-Za-z0-9][A-Za-z0-9_.-]{0,63}){0,3}")
_BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}")
_PATH = re.compile(r"[A-Za-z0-9_.@+-]{1,100}(?:/[A-Za-z0-9_.@+-]{1,100}){0,9}")
_SHA = re.compile(r"[0-9a-f]{40}")
_ID = {"type": "integer", "minimum": 1, "maximum": 2**32 - 1}
_PULL_ID = object_schema({"number": _ID}, ("number",))
_ITEM = object_schema({"number": _ID, "title": text_schema(240), "state": text_schema(32),
                       "url": text_schema(320), "body": text_schema(1200)},
                      ("number", "title", "state", "url", "body"))
_ITEMS = object_schema({"items": list_schema(_ITEM, 10)}, ("items",))
_FILE = object_schema({"path": text_schema(240), "sha": text_schema(40, minimum=40),
                       "text": text_schema(24_000), "truncated": {"type": "boolean"}},
                      ("path", "sha", "text", "truncated"))
_PATCH = object_schema({"path": text_schema(240), "status": text_schema(32),
                        "patch": text_schema(6000), "truncated": {"type": "boolean"}},
                       ("path", "status", "patch", "truncated"))
_BRANCH_ITEM = object_schema({"name": text_schema(256, minimum=1), "sha": text_schema(40, minimum=40)},
                             ("name", "sha"))
_RECEIPT = object_schema({"id": {"type": "integer", "minimum": 1}, "url": text_schema(320)}, ("id", "url"))
_COMMIT = text_schema(40, minimum=40)


def _safe_ref(value):
    return isinstance(value, str) and _REF.fullmatch(value) is not None and not any(
        ".." in part or part.endswith((".", ".lock")) for part in value.split("/")
    )


def _sha(value, *, provider=False):
    if not isinstance(value, str) or _SHA.fullmatch(value) is None:
        raise IntegrationError("invalid_response" if provider else "invalid_arguments", "A full Git commit SHA is required")
    return value


def _number(row, field):
    value = row.get(field) if isinstance(row, dict) else None
    limit = 2**53 - 1 if field == "id" else 2**32 - 1
    if type(value) is not int or not 1 <= value <= limit:
        raise IntegrationError("invalid_response", "GitHub returned an invalid record identifier")
    return value


def _rows(payload):
    if not isinstance(payload, list) or any(not isinstance(item, dict) for item in payload[:10]):
        raise IntegrationError("invalid_response", "GitHub returned an invalid record list")
    return payload[:10]


def _path(value):
    if (not isinstance(value, str) or len(value) > 240 or _PATH.fullmatch(value) is None
            or any(part.casefold() in {".", "..", ".git", "secrets"} or part.casefold().startswith(".env")
                   or part.casefold().endswith((".key", ".pem", ".pfx")) for part in value.split("/"))):
        raise IntegrationError("invalid_arguments", "A regular source path inside the configured repository is required")
    return "/".join(quote(part, safe="") for part in value.split("/"))


class GitHubProvider:
    def __init__(self, config):
        config_fields(config, ("repository",), ("write", "base_branch", "checkout_source"))
        repo, write, base = config["repository"], config.get("write", False), config.get("base_branch", "main")
        require_config(isinstance(repo, str) and _REPOSITORY.fullmatch(repo) is not None
                       and repo.split("/")[1] not in {".", ".."})
        require_config(type(write) is bool and _safe_ref(base))
        self.checkout_source = config.get("checkout_source")
        if "checkout_source" in config:
            require_config(write and isinstance(self.checkout_source, str)
                           and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}", self.checkout_source))
        self.repository, self.base_branch = repo, base
        self._endpoint = f"https://{_API_HOST}/repos/{repo}"
        self._web = f"https://github.com/{repo}"
        self.capabilities = {}

        def add(name, title, schema, result, description, effect="read"):
            method, path = _ROUTES[name]
            self.capabilities[name] = Capability(
                name, title, schema, result, effect=effect, destinations=(_API_HOST,),
                description=f"{description} Endpoint {method} {self._endpoint}{path}",
            )

        add("repo.info", "Inspect GitHub repository", object_schema(), object_schema(
            {"repository": text_schema(140), "description": text_schema(800), "default_branch": text_schema(256),
             "url": text_schema(320), "private": {"type": "boolean"}},
            ("repository", "description", "default_branch", "url", "private"),
        ), "Read metadata for the configured repository.")
        add("contents.read", "Read a GitHub source file", object_schema({"path": text_schema(240, minimum=1)}, ("path",)),
            _FILE, f"Read a bounded UTF-8 file from branch {self.base_branch}.")
        add("issues.list", "List GitHub issues", object_schema(), _ITEMS, "Read up to ten open issues in the configured repository.")
        add("issue.inspect", "Inspect a GitHub issue", _PULL_ID, _ITEM, "Read one issue by exact number.")
        add("branch.inspect", "Inspect a GitHub branch", object_schema({"name": text_schema(256, minimum=1)}, ("name",)),
            _BRANCH_ITEM, "Read the head commit of one exact branch.")
        add("branches.list", "List GitHub branches", object_schema(), object_schema(
            {"items": list_schema(_BRANCH_ITEM, 10)}, ("items",),
        ), "Read up to ten branch names and head commits.")
        commit = text_schema(40, minimum=40)
        count = {"type": "integer", "minimum": 0, "maximum": 10**7}
        change = object_schema({"path": text_schema(240), "additions": count, "deletions": count},
                               ("path", "additions", "deletions"))
        add("compare.inspect", "Review exact GitHub changes", object_schema({"base": commit, "head": commit}, ("base", "head")),
            object_schema({"base": commit, "head": commit, "files": list_schema(change, 10)}, ("base", "head", "files")),
            "Read change counts for a small branch ahead of an exact base. No patch bodies enter the receipt.")
        add("pulls.list", "List GitHub pull requests", object_schema(), _ITEMS,
            "Read up to ten open pull requests in the configured repository.")
        add("pulls.files", "Inspect GitHub pull request changes", _PULL_ID, object_schema(
            {"items": list_schema(_PATCH, 10)}, ("items",),
        ), "Read up to ten pull request patches for review.")
        if write:
            add("branch.create", "Create GitHub review branch", object_schema(
                {"name": text_schema(48, minimum=1), "sha": text_schema(40, minimum=40)}, ("name", "sha"),
            ), _BRANCH_ITEM, "Create a new relay/ branch at the exact approved commit.", "reversible_write")
            add("issue.comment", "Comment on a GitHub issue", object_schema(
                {"number": _ID, "body": text_schema(3000, minimum=1)}, ("number", "body"),
            ), _RECEIPT, "Publish one approved comment on the specified issue.", "external_communication")
            draft_fields = {"branch": text_schema(48, minimum=1), "title": text_schema(240, minimum=1), "body": text_schema(3000)}
            add("pull.create", "Open a GitHub draft pull request", object_schema(draft_fields, tuple(draft_fields)),
                _RECEIPT, f"Open a draft from an approved relay/ branch into {self.base_branch}.",
                "external_communication")
            pinned_fields = {**draft_fields, "head_sha": _COMMIT, "base_sha": _COMMIT}
            proof = {**_RECEIPT["properties"], "head_sha": _COMMIT, "base_sha": _COMMIT}
            add("pull.create_pinned", "Open a revision-checked GitHub draft", object_schema({**pinned_fields, "delivery_receipt": text_schema(32, minimum=32)}, tuple(pinned_fields)),
                object_schema(proof, tuple(proof)), f"Verify both branch tips before opening a draft into {self.base_branch}.",
                "external_communication")
            add("pull.review", "Send a review comment", object_schema(
                {"number": _ID, "sha": text_schema(40, minimum=40), "body": text_schema(3000, minimum=1)},
                ("number", "sha", "body"),
            ), _RECEIPT, "Publish a review comment against the exact commit.",
                "external_communication")

        if self.checkout_source:
            self.capabilities.update(github_delivery.capabilities())

    def _branch(self, name):
        if not isinstance(name, str) or _BRANCH.fullmatch(name) is None:
            raise IntegrationError("invalid_arguments", "A simple review branch suffix is required")
        return f"relay/{name}"

    def _request(self, name, args):
        if name not in self.capabilities:
            raise IntegrationError("capability_denied", "GitHub capability is unavailable")
        validate_value(self.capabilities[name].input_schema, args)
        method, route = _ROUTES[name]
        if name == "contents.read":
            route = route.format(path=_path(args["path"])) + "?" + urlencode({"ref": self.base_branch})
        if name == "branch.inspect":
            if not _safe_ref(args["name"]):
                raise IntegrationError("invalid_arguments", "An exact valid repository branch is required")
            route = route.format(name=quote(args["name"], safe=""))
        if name == "compare.inspect":
            route = route.format(base=_sha(args["base"]), head=_sha(args["head"]))
        if "number" in args:
            route = route.format(number=args["number"])
        if name == "branch.create":
            return method, route, {"ref": "refs/heads/" + self._branch(args["name"]), "sha": _sha(args["sha"])}
        if name == "issue.comment":
            return method, route, {"body": args["body"]}
        if name in {"pull.create", "pull.create_pinned"}:
            if name == "pull.create_pinned":
                _sha(args["head_sha"])
                _sha(args["base_sha"])
            return method, route, {"title": args["title"], "body": args["body"], "head": self._branch(args["branch"]),
                                   "base": self.base_branch, "draft": True, "maintainer_can_modify": False}
        if name == "pull.review":
            return method, route, {"event": "COMMENT", "commit_id": _sha(args["sha"]), "body": args["body"]}
        return method, route, None

    def approval_targets(self, name, args):
        if name in github_delivery.PREPARED:
            return github_delivery.targets(self, name, args)
        method, route, body = self._request(name, args)
        if name == "pull.create_pinned":
            return (*self.approval_targets("branch.inspect", {"name": body["head"]}),
                    *self.approval_targets("branch.inspect", {"name": body["base"]}), f"{method} {self._endpoint}{route}")
        return (f"{method} {self._endpoint}{route}",)

    async def invoke(self, name, args, *, credential=None, transport=None):
        if name == github_delivery.PUBLISH:
            raise IntegrationError("capability_denied", "Publishing requires the broker's approved adopted bytes")
        if name in {github_delivery.INSPECT_BRANCH, github_delivery.INSPECT_PULL} and name in self.capabilities:
            return await github_delivery.inspect(self, name, args, credential=credential, transport=transport)
        method, route, body = self._request(name, args)
        capability = self.capabilities[name]
        if method == "POST" and not credential:
            raise WriteNotSent("credential_required", "GitHub mutations require a scoped repository credential")
        if name == "pull.create_pinned":
            # GitHub accepts branch names on PR creation. Recheck its returned commits as well.
            for side in ("head", "base"):
                try:
                    branch = await self.invoke("branch.inspect", {"name": body[side]}, credential=credential, transport=transport)
                except IntegrationError as error:
                    raise WriteNotSent(error.code, "Could not verify the approved branch revision") from None
                if branch["sha"] != args[side + "_sha"]:
                    raise WriteNotSent("conflict", "Branch revision changed since review")
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": _API_VERSION}
        if credential:
            headers["Authorization"] = f"Bearer {credential}"
        if body is not None:
            headers["Content-Type"] = "application/json"
            body = request_json(body)
        result = await http_request(transport, capability, method, self._endpoint + route, headers=headers, body=body)
        payload = json_response(result)
        output = self._project(name, payload, args)
        return validate_value(capability.output_schema, output)

    def _project(self, name, data, args):
        if name == "compare.inspect":
            if not isinstance(data, dict):
                raise IntegrationError("invalid_response", "GitHub comparison was unavailable")
            commits, files = data.get("commits"), data.get("files")
            if (data.get("status") != "ahead" or not isinstance(commits, list) or not 1 <= len(commits) <= 30
                    or type(data.get("ahead_by")) is not int or data["ahead_by"] != len(commits)
                    or not isinstance(data.get("base_commit"), dict) or data["base_commit"].get("sha") != args["base"]
                    or not isinstance(data.get("merge_base_commit"), dict) or data["merge_base_commit"].get("sha") != args["base"]
                    or not isinstance(commits[-1], dict) or commits[-1].get("sha") != args["head"]
                    or not isinstance(files, list) or not 1 <= len(files) <= 10):
                raise IntegrationError("invalid_response", "Comparison must match both commits and fit the review limits")
            changes = []
            for row in files:
                if not isinstance(row, dict) or any(type(row.get(k)) is not int or not 0 <= row[k] <= 10**7 for k in ("additions", "deletions")):
                    raise IntegrationError("invalid_response", "GitHub returned invalid change counts")
                _path(row.get("filename"))
                changes.append({"path": row["filename"], "additions": row["additions"], "deletions": row["deletions"]})
            if len({row["path"] for row in changes}) != len(changes):
                raise IntegrationError("invalid_response", "GitHub returned duplicate changed files")
            return {"base": args["base"], "head": args["head"], "files": changes}
        if name == "issues.list" or name == "pulls.list":
            issues = name == "issues.list"
            return {"items": [self._item(row, issues) for row in _rows(data) if not (issues and "pull_request" in row)]}
        if name == "branches.list":
            return {"items": [self._branch_record(row) for row in _rows(data)]}
        if name == "pulls.files":
            return {"items": [
                {"path": clean_text(row.get("filename"), 240), "status": clean_text(row.get("status"), 32),
                 "patch": clean_text(row.get("patch"), 6000),
                 "truncated": not isinstance(row.get("patch"), str) or len(row["patch"]) > 6000}
                for row in _rows(data)
            ]}
        if not isinstance(data, dict):
            raise IntegrationError("invalid_response", "GitHub returned an invalid record")
        if name == "branch.inspect":
            if data.get("name") != args["name"]:
                raise IntegrationError("invalid_response", "GitHub returned a different branch")
            return self._branch_record(data)
        if name == "issue.inspect":
            source = data.get("repository_url", self._endpoint)
            if ("pull_request" in data or _number(data, "number") != args["number"]
                    or not isinstance(source, str) or source.casefold() != self._endpoint.casefold()):
                raise IntegrationError("invalid_response", "GitHub returned a different issue")
            return self._item(data, True)
        if name == "repo.info":
            full_name, private, default_branch = data.get("full_name"), data.get("private"), data.get("default_branch")
            if (not isinstance(full_name, str) or full_name.lower() != self.repository.lower() or type(private) is not bool
                    or not isinstance(default_branch, str) or not default_branch or len(default_branch) > 256):
                raise IntegrationError("invalid_response", "GitHub repository metadata did not match the configured scope")
            return {"repository": self.repository, "description": clean_text(data.get("description"), 800),
                    "default_branch": clean_text(default_branch, 256), "url": self._web, "private": private}
        if name == "contents.read":
            return self._content(data, args["path"])
        if name == "branch.create":
            branch = self._branch(args["name"])
            record = self._branch_record({"name": branch, "commit": data.get("object")})
            if data.get("ref") != f"refs/heads/{branch}" or record["sha"] != args["sha"]:
                raise IntegrationError("invalid_response", "GitHub did not confirm the approved branch and commit")
            return record
        if name == "pull.create":
            number = _number(data, "number")
            return {"id": number, "url": f"{self._web}/pull/{number}"}
        if name == "pull.create_pinned":
            if "delivery_receipt" in args and (data.get("state") != "open" or data.get("title") != args["title"]
                                                or (data.get("body") or "") != args["body"]):
                raise IntegrationError("unconfirmed_write", "GitHub did not confirm the reviewed draft state and text")
            refs = {"head": self._branch(args["branch"]), "base": self.base_branch}
            for side, expected in refs.items():
                ref = data.get(side)
                repo = ref.get("repo") if isinstance(ref, dict) else None
                full_name = repo.get("full_name") if isinstance(repo, dict) else None
                if (not isinstance(full_name, str) or full_name.casefold() != self.repository.casefold()
                        or ref.get("ref") != expected or ref.get("sha") != args[side + "_sha"] or data.get("draft") is not True):
                    raise IntegrationError("unconfirmed_write", "GitHub did not confirm the reviewed draft and branch revisions")
            number = _number(data, "number")
            return {"id": number, "url": f"{self._web}/pull/{number}", "head_sha": args["head_sha"], "base_sha": args["base_sha"]}
        identifier = _number(data, "id")
        if name == "issue.comment":
            url = f"{self._web}/issues/{args['number']}#issuecomment-{identifier}"
        else:
            url = f"{self._web}/pull/{args['number']}#pullrequestreview-{identifier}"
        return {"id": identifier, "url": url}

    def _item(self, row, issue):
        number = _number(row, "number")
        return {"number": number, "title": clean_text(row.get("title"), 240), "state": clean_text(row.get("state"), 32),
                "url": f"{self._web}/{'issues' if issue else 'pull'}/{number}", "body": clean_text(row.get("body"), 1200)}

    @staticmethod
    def _branch_record(row):
        commit = row.get("commit")
        name = clean_text(row.get("name"), 256)
        if not name or not isinstance(commit, dict):
            raise IntegrationError("invalid_response", "GitHub returned an invalid branch")
        return {"name": name, "sha": _sha(commit.get("sha"), provider=True)}

    @staticmethod
    def _content(data, path):
        value = data.get("content")
        if (data.get("type") != "file" or data.get("encoding") != "base64"
                or not isinstance(value, str) or len(value) > 150_000):
            raise IntegrationError("unsupported_content", "GitHub did not return a bounded regular source file")
        try:
            text = base64.b64decode("".join(value.split()), validate=True).decode("utf-8")
        except (ValueError, binascii.Error, UnicodeError):
            raise IntegrationError("unsupported_content", "GitHub did not return UTF-8 source text") from None
        return {"path": path, "sha": _sha(data.get("sha"), provider=True), "text": clean_text(text, 24_000),
                "truncated": len(text) > 24_000}
