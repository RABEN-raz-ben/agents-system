"""Publish an explicitly approved adopted Git tree, and observe uncertain writes by GET."""

from hashlib import sha256
from urllib.parse import quote, urlencode

from security.credential_material import contains_credential_material

from .adapter_support import http_request, json_response, list_schema, object_schema, request_json, text_schema
from .net import MAX_REQUEST_BYTES
from .sdk import Capability, IntegrationError, WriteNotSent, validate_value

PUBLISH = "delivery.publish"
INSPECT_BRANCH = "delivery.inspect_branch"
INSPECT_PULL = "delivery.inspect_pull"
PREPARED = {PUBLISH, INSPECT_BRANCH, INSPECT_PULL}
PINS = ("commit", "candidate_id", "base_revision", "candidate_revision")
_SHA = text_schema(40, minimum=40)
_REVISION = text_schema(64, minimum=64)
_ID = text_schema(32, minimum=32)


def _record(fields):
    return object_schema(fields, tuple(fields))


def capabilities():
    file = _record({"path": text_schema(240, minimum=1), "before_blob": {"type": ["null", "string"], "maxLength": 40},
                    "sha256": _REVISION, "mode": {"type": "string", "enum": ["100644", "100755"]}})
    proof = {"source": text_schema(48, minimum=1), "commit": _SHA, "tree": _SHA, "candidate_id": _ID,
             "base_revision": _REVISION, "candidate_revision": _REVISION, "branch": text_schema(48, minimum=1),
             "files": list_schema(file, 10)}
    branch = _record({"branch": text_schema(48, minimum=1), "base_sha": _SHA, "head_sha": _SHA, "tree": _SHA})
    draft = {"branch": text_schema(48, minimum=1), "head_sha": _SHA, "base_sha": _SHA,
             "title": text_schema(240, minimum=1), "body": text_schema(3000), "receipt": _ID}
    pull = _record({"id": {"type": "integer", "minimum": 1}, "url": text_schema(320),
                    "head_sha": _SHA, "base_sha": _SHA})
    return {name: Capability(name, title, _record(args), result, effect=effect, destinations=("api.github.com",),
                             timeout=18, max_bytes=131072, description=description)
            for name, title, args, result, effect, description in (
        (PUBLISH, "Publish a verified change on a fresh review branch", proof, branch, "external_communication",
         "Send the reviewed file bytes to this repository, create Git objects and one new relay/ branch."),
        (INSPECT_BRANCH, "Reconcile a reviewed branch", {**proof, "receipt": _ID}, branch, "read",
         "Read the remote branch and commit to confirm the reviewed parent and entire tree."),
        (INSPECT_PULL, "Reconcile a reviewed draft", draft, pull, "read",
         "Find the exact open draft for the reviewed branches, commits, title and body."),
    )}


def manifest(provider, pins, branch, export):
    # An internal broker call is the only source of bytes and of the complete candidate tree.
    from .github_api import _path, _sha
    if not isinstance(export, dict) or any(export.get(k) != v for k, v in pins.items()):
        raise IntegrationError("conflict", "The broker did not confirm these adoption pins")
    if export.get("source") != provider.checkout_source:
        raise IntegrationError("capability_denied", "The checkout is not bound to this GitHub profile")
    _sha(export.get("tree"))
    _sha(pins["commit"])
    provider._branch(branch)
    if provider._branch(branch) == provider.base_branch:
        raise IntegrationError("invalid_arguments", "Choose a fresh review branch distinct from the base")
    rows = export.get("files")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 10:
        raise IntegrationError("limit", "Delivery supports one to ten changed files")
    files, contents = [], {}
    total = 0
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"path", "mode", "before_blob", "content"}:
            raise IntegrationError("invalid_response", "Invalid broker file export")
        path, content = row["path"], row["content"]
        _path(path)
        if path.casefold().startswith(".github/") or path in contents or type(content) is not str:
            raise IntegrationError("capability_denied", "Invalid or duplicate source file")
        if row["before_blob"] is not None:
            _sha(row["before_blob"])
        encoded = content.encode("utf-8")
        if contains_credential_material(encoded):
            raise IntegrationError("capability_denied", "Selected source contains credential material")
        total += len(encoded)
        contents[path] = content
        files.append({"path": path, "mode": row["mode"], "before_blob": row["before_blob"],
                      "sha256": sha256(encoded).hexdigest()})
    if total > 24_000:
        raise IntegrationError("limit", "Reviewed delivery is limited to 24,000 UTF-8 source bytes")
    result = {**pins, "tree": export["tree"], "source": export["source"], "branch": branch,
              "files": sorted(files, key=lambda item: item["path"])}
    validate_value(provider.capabilities[PUBLISH].input_schema, result)
    if len(request_json(_tree_request("0" * 40, result["files"], contents))) > MAX_REQUEST_BYTES:
        raise IntegrationError("limit", "Escaped GitHub tree payload exceeds the transfer limit")
    return result, contents


def _routes(provider, args):
    base = "/branches/" + quote(provider.base_branch, safe="")
    head = "/branches/" + quote(provider._branch(args["branch"]), safe="")
    return base, head


def _pulls_route(provider, args):
    query = urlencode({"state": "open", "head": provider.repository.split("/")[0] + ":" + provider._branch(args["branch"]),
                       "base": provider.base_branch, "per_page": 2})
    return "/pulls?" + query


def targets(provider, name, args):
    base, head = _routes(provider, args)
    if name == INSPECT_PULL:
        routes = [("GET", _pulls_route(provider, args))]
    elif name == INSPECT_BRANCH:
        routes = [("GET", head), ("GET", "/git/commits/{observed_head_sha}")]
    else:
        routes = [("GET", base), ("GET", head), ("GET", "/git/commits/" + args["commit"]),
                  ("POST", "/git/trees"), ("POST", "/git/commits"), ("POST", "/git/refs"),
                  ("GET", "/git/commits/{observed_head_sha}")]
    return tuple(f"{method} {provider._endpoint}{route}" for method, route in routes)


class _GitData:
    def __init__(self, provider, name, credential, transport):
        self.provider, self.cap, self.transport = provider, provider.capabilities[name], transport
        self.headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2026-03-10"}
        if credential:
            self.headers["Authorization"] = "Bearer " + credential

    async def request(self, method, route, body=None, *, missing=False):
        try:
            response = await http_request(self.transport, self.cap, method, self.provider._endpoint + route,
                                          headers=self.headers if body is None else {**self.headers, "Content-Type": "application/json"},
                                          body=None if body is None else request_json(body),
                                          status_errors={404: ("missing_ref", "GitHub did not find the resource")} if missing else None)
        except IntegrationError as error:
            if missing and error.code == "missing_ref":
                return None
            raise
        result = json_response(response)
        if result is None:
            raise IntegrationError("invalid_response", "GitHub returned an empty record")
        return result


def _object_sha(data, key):
    from .github_api import _sha
    if not isinstance(data, dict) or not isinstance(data.get(key), dict):
        raise IntegrationError("invalid_response", "GitHub returned an invalid object")
    return _sha(data[key].get("sha"), provider=True)


def _verified_commit(data, sha, args):
    if (not isinstance(data, dict) or data.get("sha") != sha or _object_sha(data, "tree") != args["tree"]
            or data.get("message") != "Relay verified change " + args["candidate_id"]
            or not isinstance(data.get("parents"), list) or len(data["parents"]) != 1
            or not isinstance(data["parents"][0], dict) or data["parents"][0].get("sha") != args["commit"]):
        raise IntegrationError("unconfirmed_write", "GitHub did not confirm the approved commit, parent and tree")


async def _observe_branch(client, args):
    provider = client.provider
    _, head = _routes(provider, args)
    data = await client.request("GET", head)
    ref = provider._project("branch.inspect", data, {"name": provider._branch(args["branch"])})
    sha = ref["sha"]
    _verified_commit(await client.request("GET", "/git/commits/" + sha), sha, args)
    return {"branch": args["branch"], "base_sha": args["commit"], "head_sha": sha, "tree": args["tree"]}


async def inspect(provider, name, args, *, credential, transport):
    client = _GitData(provider, name, credential, transport)
    if name == INSPECT_BRANCH:
        return await _observe_branch(client, args)
    rows = await client.request("GET", _pulls_route(provider, args))
    if (not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict)
            or rows[0].get("state") != "open" or rows[0].get("title") != args["title"]
            or rows[0].get("body", "") != args["body"]):
        raise IntegrationError("unconfirmed_write", "A unique matching open draft could not be confirmed")
    return provider._project("pull.create_pinned", rows[0], args)


def _tree_request(base_tree, files, contents):
    entries = [{"path": f["path"], "mode": f["mode"], "type": "blob", "content": contents[f["path"]]} for f in files]
    return {"base_tree": base_tree, "tree": entries}


async def publish(provider, args, contents, *, credential, transport):
    from .github_api import _sha
    client = _GitData(provider, PUBLISH, credential, transport)
    base, head = _routes(provider, args)
    if not credential:
        raise WriteNotSent("credential_required", "GitHub delivery requires a scoped repository credential")

    async def check_base():
        branch = provider._project("branch.inspect", await client.request("GET", base), {"name": provider.base_branch})
        if branch["sha"] != args["commit"]:
            raise IntegrationError("conflict", "The target base advanced since the reviewed checkout")

    try:
        await check_base()
        if await client.request("GET", head, missing=True) is not None:
            raise IntegrationError("conflict", "The proposed delivery branch already exists")
        original = await client.request("GET", "/git/commits/" + args["commit"])
        if not isinstance(original, dict) or original.get("sha") != args["commit"]:
            raise IntegrationError("conflict", "GitHub did not confirm the checkout base")
        base_tree = _object_sha(original, "tree")
    except IntegrationError as error:
        raise WriteNotSent(error.code, str(error)) from None

    tree = await client.request("POST", "/git/trees", _tree_request(base_tree, args["files"], contents))
    if not isinstance(tree, dict) or tree.get("sha") != args["tree"]:
        raise IntegrationError("unconfirmed_write", "The complete GitHub tree differs from the adopted checkout")
    commit = await client.request("POST", "/git/commits", {"tree": args["tree"], "parents": [args["commit"]],
                                  "message": "Relay verified change " + args["candidate_id"]})
    sha = _sha(commit.get("sha") if isinstance(commit, dict) else None, provider=True)
    _verified_commit(commit, sha, args)
    await check_base()
    ref = await client.request("POST", "/git/refs", {"ref": "refs/heads/" + provider._branch(args["branch"]), "sha": sha})
    provider._project("branch.create", ref, {"name": args["branch"], "sha": sha})
    observed = await _observe_branch(client, args)
    if observed["head_sha"] != sha:
        raise IntegrationError("unconfirmed_write", "The delivery branch moved before read-back")
    return observed
