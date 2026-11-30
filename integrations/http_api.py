"""Fixed-operation HTTP providers and a scoped infrastructure profile."""

from __future__ import annotations

import re
from urllib.parse import urlencode, urlsplit

from security.integration_vault import redact

from .adapter_support import (
    clean_text, config_fields, endpoint_path, http_request, json_response, object_schema,
    request_json, require_config, text_schema,
)
from .net import MAX_URL_LENGTH, NetworkDenied, host_of
from .sdk import Capability, IntegrationError


_OPERATION = re.compile(r"[a-z][a-z0-9_.-]{0,39}")
_ARGUMENT = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,39}")
_CREDENTIAL_KEYS = {"apikey", "authorization", "bearer", "clientsecret", "credential", "password",
                    "refreshtoken", "secret", "token", "accesstoken", "xapikey", "xsubscriptiontoken"}
_METHODS = {
    "GET": {"read"}, "HEAD": {"read"}, "POST": {"reversible_write", "external_communication", "production"},
    "PUT": {"reversible_write", "production"}, "PATCH": {"reversible_write", "production"},
    "DELETE": {"destructive", "production"},
}
_INFRASTRUCTURE = {"health": ("GET", "read"), "logs": ("GET", "read"), "metrics": ("GET", "read"),
                   "deploy": ("POST", "production")}
_TYPES = {
    "string": text_schema(1600),
    "integer": {"type": "integer", "minimum": -1_000_000_000, "maximum": 1_000_000_000},
    "boolean": {"type": "boolean"},
}
_TEXT_RESULT = object_schema({"status": {"type": "integer", "minimum": 200, "maximum": 299},
                              "text": text_schema(24_000), "media_type": text_schema(80)},
                             ("status", "text", "media_type"))


def _argument_name(key):
    return (isinstance(key, str) and _ARGUMENT.fullmatch(key) is not None
            and re.sub(r"[-_.]", "", key.lower()) not in _CREDENTIAL_KEYS)


def _query_string(query):
    try:
        return "?" + urlencode(query) if query else ""
    except UnicodeEncodeError:
        raise IntegrationError("invalid_arguments", "Invalid HTTP query text") from None


class FixedHTTP:
    def __init__(self, config, *, infrastructure=False):
        config_fields(config, ("origin", "operations"), ("auth",))
        origin, operations, auth = config["origin"], config["operations"], config.get("auth", "none")
        try:
            host = host_of(origin)
        except NetworkDenied:
            raise IntegrationError("invalid_config", "An approved public HTTPS origin is required") from None
        parts = urlsplit(origin)
        require_config(parts.path in ("", "/") and not parts.query and auth in ("none", "bearer"))
        require_config(type(operations) is dict and 1 <= len(operations) <= 12)
        self.origin, self.host, self.auth = f"https://{host}", host, auth
        self.operations = {}
        self.capabilities = {}
        for name, config in operations.items():
            self._register(name, config, infrastructure)

    def _register(self, name, config, infrastructure):
        require_config(isinstance(name, str) and _OPERATION.fullmatch(name) is not None)
        config_fields(config, ("method", "path", "effect"), ("format", "inputs", "fixed_query"))
        method, path, effect = config["method"], endpoint_path(config["path"]), config["effect"]
        format_, inputs, fixed = config.get("format", "json"), config.get("inputs", {}), config.get("fixed_query", {})
        require_config(isinstance(method, str) and method in _METHODS and isinstance(effect, str)
                       and effect in _METHODS[method] and format_ in ("json", "text"))
        require_config(type(inputs) is dict and type(fixed) is dict and len(inputs) <= 12 and len(fixed) <= 12)
        require_config(all(_argument_name(key) and isinstance(kind, str) and kind in _TYPES
                           for key, kind in inputs.items()))
        require_config(all(_argument_name(key) and isinstance(value, str) and clean_text(value, 200) == value
                           for key, value in fixed.items()) and len(_query_string(fixed)) <= 400)
        require_config(not set(inputs).intersection(fixed))
        if infrastructure:
            require_config(_INFRASTRUCTURE.get(name) == (method, effect) and not inputs)
            require_config(effect != "production" or self.auth == "bearer")
        self.operations[name] = (method, path, format_, dict(inputs), dict(fixed))
        self.capabilities[name] = Capability(
            name, name.replace("_", " ").replace(".", " ").capitalize(),
            object_schema({key: _TYPES[kind] for key, kind in inputs.items()}, inputs),
            _TEXT_RESULT, effect=effect, destinations=(self.host,),
            description=f"Send the approved operation to {method} {self.origin}{path}{_query_string(fixed)}.",
        )

    @staticmethod
    def _args(values, inputs):
        if type(values) is not dict or values.keys() != inputs.keys():
            raise IntegrationError("invalid_arguments", "The request must match the configured operation inputs")
        for name, kind in inputs.items():
            value = values[name]
            if (kind == "string" and (type(value) is not str or clean_text(value, 1600) != value)
                    or kind == "integer" and (type(value) is not int or abs(value) > 1_000_000_000)
                    or kind == "boolean" and type(value) is not bool):
                raise IntegrationError("invalid_arguments", "The request must match the configured operation inputs")

    def _operation(self, name, args):
        if name not in self.operations:
            raise IntegrationError("capability_denied", "HTTP operation is unavailable")
        method, path, format_, inputs, fixed = self.operations[name]
        self._args(args, inputs)
        query = dict(fixed)
        if method in ("GET", "HEAD"):
            query.update({key: str(value).lower() if type(value) is bool else value for key, value in args.items()})
        url = self.origin + path + _query_string(query)
        if len(url) > MAX_URL_LENGTH:
            raise IntegrationError("invalid_arguments", "The approved HTTP query exceeds the URL byte limit")
        return method, url, format_, self.origin + path + _query_string(fixed)

    def approval_targets(self, name, args):
        method, _, _, fixed_endpoint = self._operation(name, args)
        # Caller parameters are already rendered separately on the approval card.
        return (f"{method} {fixed_endpoint}",)

    async def invoke(self, name, args, *, credential=None, transport=None):
        method, url, format_, _ = self._operation(name, args)
        headers = {"Accept": "application/json" if format_ == "json" else "text/plain"}
        if self.auth == "bearer":
            if not credential:
                raise IntegrationError("credential_required", "This HTTP operation needs an administrator-configured bearer token")
            headers["Authorization"] = f"Bearer {credential}"
        body = None
        if method not in ("GET", "HEAD"):
            headers["Content-Type"] = "application/json"
            body = request_json(args)
        response = await http_request(transport, self.capabilities[name], method, url, headers=headers, body=body)
        media = clean_text(response.headers.get("content-type", "").partition(";")[0], 80)
        if format_ == "json" and response.body:
            # Preserve a compact representation as inert text, including valid scalar and array replies.
            text = request_json(redact(json_response(response), ())).decode("utf-8")
        else:
            text = response.body.decode("utf-8", errors="replace")
        return {"status": response.status, "text": clean_text(text, 24_000), "media_type": media}
