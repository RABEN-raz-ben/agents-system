"""Bounded MCP Streamable HTTP for administrator-selected endpoints and tool schemas."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
import hashlib
import json
import re
import unicodedata
from urllib.parse import urlsplit

from .adapter_support import list_schema, object_schema, text_schema
from .mcp_schema import MAX_SCHEMA_BYTES, SchemaError, bounded_json, check_schema, validate_value
from .net import NetworkDenied, NetworkUnavailable, PublicHTTP, host_of
from .sdk import Capability, EFFECTS, IntegrationError

MODERN = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26")
PROTOCOLS = (MODERN, *LEGACY)
MAX_REPLY_BYTES = 131_072
MAX_ARGUMENT_BYTES = 16_384
TIMEOUT = 12
_MAX_PAGES = 3
_MAX_TOOLS = 32
_MAX_TEXT = 8192
_TOOL = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_ALIAS = re.compile(r"[a-z][a-z0-9_-]{0,30}")
_DIGEST = re.compile(r"[a-f0-9]{64}")
_PATH = re.compile(r"/[A-Za-z0-9._~/-]*")
_VISIBLE = re.compile(r"[!-~]{1,256}")
_BEARER = re.compile(r"[A-Za-z0-9._~+/-]{1,4080}={0,8}")
_CLIENT = {"name": "Relay", "version": "1.0.0"}
_NO_ARGS = object_schema()


class MCPError(RuntimeError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _endpoint(url):
    if type(url) is not str or len(url) > 320 or "?" in url:
        raise ValueError("MCP requires a fixed HTTPS endpoint without URL credentials or query")
    try:
        host = host_of(url)
    except NetworkDenied:
        raise ValueError("MCP requires a fixed public HTTPS endpoint") from None
    parsed = urlsplit(url)
    if (not _PATH.fullmatch(parsed.path or "/") or "//" in parsed.path
            or any(part in {".", ".."} for part in parsed.path.split("/"))):
        raise ValueError("Invalid MCP host or endpoint path")
    return host


def schema_digest(input_schema, output_schema=None):
    """Pin the remote schema pair before authorizing a tool."""
    pair = {"inputSchema": input_schema, "outputSchema": output_schema}
    return hashlib.sha256(bounded_json(pair, 2 * MAX_SCHEMA_BYTES + 64)).hexdigest()


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON member")
        result[key] = value
    return result


def _reject_constant(_):
    raise ValueError("Invalid JSON number")


def _decode(body):
    try:
        item = json.loads(body, object_pairs_hook=_unique, parse_constant=_reject_constant)
        if type(item) is not dict:
            raise ValueError
    except (ValueError, UnicodeError, RecursionError):
        raise MCPError("mcp_invalid_response", "The MCP endpoint returned an invalid JSON object") from None
    return item


def _response_frame(response, expected):
    if type(response.body) is not bytes or len(response.body) > MAX_REPLY_BYTES:
        raise MCPError("mcp_invalid_response", "The MCP response exceeded its bounds")
    content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type == "application/json":
        return _decode(response.body.decode("utf-8", errors="strict"))
    if content_type != "text/event-stream":
        raise MCPError("mcp_invalid_response", "The MCP endpoint returned an unsupported content type")
    try:
        text = response.body.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeError:
        raise MCPError("mcp_invalid_response", "The MCP event stream was not UTF-8") from None
    matched = None
    count = 0
    # Finite request-scoped streams only. The transport applies deadline and byte bounds.
    for block in text.split("\n\n"):
        rows = [line[5:].removeprefix(" ") for line in block.split("\n") if line.startswith("data:")]
        payload = "\n".join(rows)
        if not payload.strip():
            continue
        count += 1
        if count > 64:
            raise MCPError("mcp_invalid_response", "The MCP event stream exceeded its event limit")
        item = _decode(payload)
        if "method" in item:
            if (item.get("jsonrpc") != "2.0" or "id" in item or type(item["method"]) is not str
                    or not item["method"].startswith("notifications/")):
                raise MCPError("mcp_interaction_denied", "Server-initiated MCP requests are outside this grant")
            continue
        if type(item.get("id")) is int and item["id"] == expected:
            if matched is not None:
                raise MCPError("mcp_invalid_response", "The MCP event stream contained duplicate results")
            matched = item
    if matched is None:
        raise MCPError("mcp_invalid_response", "The MCP event stream did not return the requested result")
    return matched


def _presentation(value, maximum=200):
    if type(value) is not str:
        return ""
    return "".join(ch for ch in value if unicodedata.category(ch) not in {"Cc", "Cf", "Cs"})[:maximum]


def _reject_secret_echo(value, *private):
    secrets = tuple(secret for secret in private if secret)
    if not secrets:
        return
    pending = [value]
    while pending:
        item = pending.pop()
        if type(item) is str and any(secret in item for secret in secrets):
            raise MCPError("mcp_sensitive_output", "The MCP response included a transport credential")
        if type(item) is dict:
            pending.extend(item.keys())
            pending.extend(item.values())
        elif type(item) is list:
            pending.extend(item)


@dataclass(frozen=True)
class ToolGrant:
    name: str
    alias: str
    effect: str
    input_schema: dict
    output_schema: dict | None
    schema_digest: str
    description: str


def _grants(rows, *, protocol):
    if type(rows) is not list or len(rows) > _MAX_TOOLS:
        raise ValueError("Invalid MCP tool grant list")
    entries = []
    for row in rows:
        required = {"name", "alias", "effect", "input_schema", "schema_digest"}
        if type(row) is not dict or not required <= row.keys() or row.keys() - required - {"output_schema", "description"}:
            raise ValueError("Invalid MCP tool grant fields")
        if (type(row["name"]) is not str or not _TOOL.fullmatch(row["name"])
                or type(row["alias"]) is not str or not _ALIAS.fullmatch(row["alias"])
                or type(row["effect"]) is not str or row["effect"] not in EFFECTS
                or type(row["schema_digest"]) is not str or not _DIGEST.fullmatch(row["schema_digest"])):
            raise ValueError("Invalid MCP tool identity, effect or pin")
        input_schema = check_schema(row["input_schema"], object_only=True)
        output_schema = row.get("output_schema")
        if output_schema is not None:
            check_schema(output_schema, object_only=protocol in LEGACY)
        if schema_digest(input_schema, output_schema) != row["schema_digest"]:
            raise ValueError("The approved schemas do not match their MCP digest")
        description = row.get("description", f"Call the reviewed MCP tool {row['name']}.")
        if type(description) is not str or not 1 <= len(description) <= 240 or _presentation(description, 240) != description:
            raise ValueError("Invalid approved MCP tool description")
        entries.append(ToolGrant(row["name"], row["alias"], row["effect"], input_schema,
                                 output_schema, row["schema_digest"], description))
    if len({entry.name for entry in entries}) != len(entries) or len({entry.alias for entry in entries}) != len(entries):
        raise ValueError("MCP grant names and aliases must be unique")
    return entries


class _Connection:
    def __init__(self, client):
        self.client = client
        self.protocol = client.protocol
        self.session_id = None
        self.counter = 0

    def _headers(self):
        headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
        if self.client.token:
            headers["Authorization"] = "Bearer " + self.client.token
        if self.session_id:
            headers["MCP-Session-Id"] = self.session_id
        return headers

    async def _request(self, method, *, headers, body=b"", timeout=5):
        try:
            return await self.client.transport.request(
                method, self.client.endpoint, allowed_hosts={self.client.host}, headers=headers,
                body=body, max_bytes=MAX_REPLY_BYTES, timeout=timeout,
            )
        except NetworkDenied:
            raise MCPError("destination_denied", "The configured MCP endpoint failed network policy") from None
        except (NetworkUnavailable, OSError):
            raise MCPError("mcp_unavailable", "The configured MCP endpoint did not respond") from None

    async def rpc(self, method, params=None, *, notification=False):
        headers = self._headers()
        if method != "initialize":
            headers["MCP-Protocol-Version"] = self.protocol
        if self.protocol == MODERN:
            headers["Mcp-Method"] = method
            if method == "tools/call":
                headers["Mcp-Name"] = params["name"]
            params = {**(params or {}), "_meta": {
                "io.modelcontextprotocol/protocolVersion": self.protocol,
                "io.modelcontextprotocol/clientInfo": _CLIENT,
                "io.modelcontextprotocol/clientCapabilities": {},
            }}
        request = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            request["params"] = params
        if not notification:
            self.counter += 1
            request["id"] = self.counter
        response = await self._request("POST", headers=headers, body=bounded_json(request, 24_576))
        if notification:
            if response.status == 202 and not response.body:
                return None
        elif response.status == 200:
            try:
                payload = _response_frame(response, self.counter)
            except UnicodeError:
                raise MCPError("mcp_invalid_response", "The MCP response was not UTF-8") from None
            if (payload.get("jsonrpc") != "2.0" or type(payload.get("id")) is not int
                    or payload["id"] != self.counter or "method" in payload
                    or ("error" in payload) == ("result" in payload)):
                raise MCPError("mcp_invalid_response", "The MCP endpoint returned a mismatched RPC result")
            if "error" in payload:
                raise MCPError("mcp_remote_error", "The remote MCP server refused the request")
            result = payload["result"]
            if type(result) is not dict:
                raise MCPError("mcp_invalid_response", "The MCP endpoint returned an invalid result")
            if self.protocol == MODERN and result.get("resultType") != "complete":
                raise MCPError("mcp_interaction_denied", "The MCP server requested an unsupported interaction")
            if method == "initialize":
                session = response.headers.get("mcp-session-id")
                if session:
                    if not _VISIBLE.fullmatch(session):
                        raise MCPError("mcp_invalid_response", "The MCP endpoint returned an invalid session identifier")
                    self.session_id = session
            return result
        if response.status in {401, 403}:
            raise MCPError("mcp_unauthorized", "The configured MCP credential was rejected")
        if 300 <= response.status < 400:
            raise MCPError("redirect_denied", "The configured MCP endpoint returned a redirect")
        raise MCPError("mcp_http_error", "The configured MCP endpoint returned an unexpected HTTP response")

    async def start(self):
        if self.protocol == MODERN:
            info = await self.rpc("server/discover")
            supported = info.get("supportedVersions")
            if type(supported) is not list or len(supported) > 16 or self.protocol not in supported:
                raise MCPError("mcp_protocol", "The endpoint does not offer the configured MCP revision")
            meta = info.get("_meta")
            server = meta.get("io.modelcontextprotocol/serverInfo", {}) if type(meta) is dict else {}
        else:
            info = await self.rpc("initialize", {"protocolVersion": self.protocol, "capabilities": {}, "clientInfo": _CLIENT})
            if info.get("protocolVersion") != self.protocol:
                raise MCPError("mcp_protocol", "The endpoint does not offer the configured MCP revision")
            await self.rpc("notifications/initialized", notification=True)
            server = info.get("serverInfo", {})
        capabilities = info.get("capabilities")
        if type(capabilities) is not dict or type(capabilities.get("tools")) is not dict:
            raise MCPError("mcp_protocol", "The endpoint did not advertise MCP tools")
        if type(server) is not dict:
            server = {}
        # Server instructions, icons, credentials, and session IDs stay outside outputs.
        return {"name": _presentation(server.get("name")), "version": _presentation(server.get("version"))}

    async def stop(self):
        if self.session_id:
            headers = {**self._headers(), "MCP-Protocol-Version": self.protocol}
            try:
                await self._request("DELETE", headers=headers, timeout=1)
            except MCPError:
                pass  # Remote session termination is optional and can only target this minted session.

    async def tools(self):
        rows, names, cursors = [], set(), set()
        params = {}
        for _ in range(_MAX_PAGES):
            result = await self.rpc("tools/list", params)
            tools = result.get("tools")
            if type(tools) is not list or len(rows) + len(tools) > _MAX_TOOLS:
                raise MCPError("mcp_discovery_limit", "The MCP tool listing exceeded its bounds")
            for tool in tools:
                if type(tool) is not dict or type(tool.get("name")) is not str or not _TOOL.fullmatch(tool["name"]):
                    raise MCPError("mcp_invalid_response", "The MCP endpoint returned an invalid tool name")
                if tool["name"] in names:
                    raise MCPError("mcp_invalid_response", "The MCP endpoint returned duplicate tool names")
                names.add(tool["name"])
                rows.append(tool)
            cursor = result.get("nextCursor")
            if cursor is None:
                return rows
            if type(cursor) is not str or not _VISIBLE.fullmatch(cursor) or cursor in cursors:
                raise MCPError("mcp_invalid_response", "The MCP endpoint returned an invalid tool listing cursor")
            cursors.add(cursor)
            params = {"cursor": cursor}
        raise MCPError("mcp_discovery_limit", "The MCP tool listing exceeded its page limit")


class MCPClient:
    """Deliberately scoped to one configured public endpoint and explicit revisions."""

    def __init__(self, endpoint, transport, *, token=None, protocol=LEGACY[0]):
        self.host = _endpoint(endpoint)
        if type(protocol) is not str or protocol not in PROTOCOLS:
            raise ValueError("Unsupported MCP protocol revision")
        if token is not None and (type(token) is not str or not _BEARER.fullmatch(token)):
            raise ValueError("Invalid scoped MCP bearer credential")
        self.endpoint, self.transport, self.token, self.protocol = endpoint, transport, token, protocol

    @asynccontextmanager
    async def _connection(self):
        connection = _Connection(self)
        try:
            async with asyncio.timeout(TIMEOUT):
                try:
                    identity = await connection.start()
                    yield connection, identity
                finally:
                    await connection.stop()
        except TimeoutError:
            raise MCPError("mcp_timeout", "The MCP operation reached its deadline") from None

    def _schemas(self, tool):
        input_schema = check_schema(tool.get("inputSchema"), object_only=True)
        output_schema = tool.get("outputSchema")
        if output_schema is not None:
            check_schema(output_schema, object_only=self.protocol in LEGACY)
        execution = tool.get("execution", {})
        if type(execution) is not dict or execution.get("taskSupport") == "required":
            raise SchemaError("Task execution is outside this MCP client")
        return input_schema, output_schema

    async def discover(self, *, grants=()):
        grants = {grant.name: grant for grant in grants}
        async with self._connection() as (connection, identity):
            projected = []
            for tool in await connection.tools():
                name = tool["name"]
                row = {"name": name, "description": _presentation(tool.get("description")), "supported": False, "granted": False}
                try:
                    input_schema, output_schema = self._schemas(tool)
                    _reject_secret_echo(input_schema, self.token, connection.session_id)
                    _reject_secret_echo(output_schema, self.token, connection.session_id)
                    digest = schema_digest(input_schema, output_schema)
                    row.update(
                        supported=True, schema_digest=digest,
                        input_schema_json=bounded_json(input_schema, MAX_SCHEMA_BYTES).decode("utf-8"),
                        granted=name in grants and grants[name].schema_digest == digest,
                    )
                    if output_schema is not None:
                        row["output_schema_json"] = bounded_json(output_schema, MAX_SCHEMA_BYTES).decode("utf-8")
                except SchemaError:
                    pass  # Unsupported tools remain visible for review without accepting the schema.
                projected.append(row)
            report = {"protocol": self.protocol, "server": identity, "tools": projected}
            _reject_secret_echo(report, self.token, connection.session_id)
            try:
                bounded_json(report, MAX_REPLY_BYTES)
            except SchemaError:
                raise MCPError("mcp_discovery_limit", "The MCP tool listing exceeded its output limit") from None
            return report

    async def call(self, name, arguments, *, grant):
        if not isinstance(grant, ToolGrant) or name != grant.name:
            raise MCPError("capability_denied", "This MCP server tool lacks a matching grant")
        try:
            validate_value(grant.input_schema, arguments)
            bounded_json(arguments, MAX_ARGUMENT_BYTES)
        except SchemaError:
            raise MCPError("invalid_arguments", "The arguments violate the approved MCP input schema") from None
        async with self._connection() as (connection, _):
            tool = next((row for row in await connection.tools() if row["name"] == name), None)
            try:
                if tool is None or schema_digest(*self._schemas(tool)) != grant.schema_digest:
                    raise SchemaError
            except SchemaError:
                raise MCPError("mcp_schema_changed", "The approved MCP tool schema changed or is unavailable") from None
            result = await connection.rpc("tools/call", {"name": name, "arguments": arguments})
            output = self._output(result, grant)
            _reject_secret_echo(output, self.token, connection.session_id)
            return output

    @staticmethod
    def _output(result, grant):
        if result.get("isError") is True:
            raise MCPError("mcp_tool_error", "The remote MCP tool reported a failure")
        if type(result.get("isError", False)) is not bool:
            raise MCPError("mcp_invalid_response", "The MCP tool returned an invalid error flag")
        blocks = result.get("content", [])
        if type(blocks) is not list or len(blocks) > 16:
            raise MCPError("mcp_invalid_response", "The MCP tool returned an invalid content list")
        safe = []
        for block in blocks:
            if type(block) is not dict or type(block.get("type")) is not str:
                raise MCPError("mcp_invalid_response", "The MCP tool returned malformed content")
            if block["type"] == "text":
                if type(block.get("text")) is not str or len(block["text"]) > _MAX_TEXT:
                    raise MCPError("mcp_invalid_response", "The MCP tool text exceeded its bounds")
                safe.append({"type": "text", "text": block["text"]})
        output = {"content": safe}
        if grant.output_schema is not None:
            try:
                if "structuredContent" not in result:
                    raise SchemaError
                output["structured"] = validate_value(grant.output_schema, result["structuredContent"])
            except SchemaError:
                raise MCPError("mcp_invalid_output", "The MCP result violates its approved output schema") from None
        elif blocks and not safe:
            raise MCPError("mcp_invalid_output", "The MCP tool returned no supported content")
        try:
            bounded_json(output, MAX_REPLY_BYTES)
        except SchemaError:
            raise MCPError("mcp_invalid_output", "The MCP result exceeded its output bounds") from None
        return output


_TOOL_METADATA = object_schema({
    "name": text_schema(64, minimum=1),
    "description": text_schema(200),
    "supported": {"type": "boolean"},
    "granted": {"type": "boolean"},
    "schema_digest": text_schema(64, minimum=64),
    "input_schema_json": text_schema(MAX_SCHEMA_BYTES),
    "output_schema_json": text_schema(MAX_SCHEMA_BYTES),
}, ("name", "description", "supported", "granted"))
_DISCOVERY = object_schema({
    "protocol": {"type": "string", "enum": list(PROTOCOLS)},
    "server": object_schema({"name": text_schema(200), "version": text_schema(200)}, ("name", "version")),
    "tools": list_schema(_TOOL_METADATA, _MAX_TOOLS),
}, ("protocol", "server", "tools"))
_TOOL_TEXT = list_schema(object_schema({
    "type": {"type": "string", "const": "text"},
    "text": text_schema(_MAX_TEXT),
}, ("type", "text")), 16)


def _output_schema(grant):
    fields = {"content": _TOOL_TEXT}
    if grant.output_schema is not None:
        fields["structured"] = grant.output_schema
    return object_schema(fields, tuple(fields))


class MCPAdapter:
    def __init__(self, endpoint, protocol, grants):
        self.endpoint, self.protocol = endpoint, protocol
        self._grants = {f"tool.{grant.alias}": grant for grant in grants}
        _endpoint(endpoint)
        destinations = (endpoint,)
        self.capabilities = {
            "discover": Capability(
                "discover", "Discover MCP tools", _NO_ARGS, _DISCOVERY, "external_communication",
                timeout=TIMEOUT, max_bytes=MAX_REPLY_BYTES, destinations=destinations,
                description=f"Discover reviewable tool schemas over MCP {protocol}.",
            )
        }
        for name, grant in self._grants.items():
            self.capabilities[name] = Capability(
                name, grant.alias, grant.input_schema, _output_schema(grant), grant.effect,
                timeout=TIMEOUT, max_bytes=MAX_REPLY_BYTES, destinations=destinations,
                description=f"MCP {protocol} tool {grant.name}. {grant.description}",
            )

    async def invoke(self, name, args, *, credential=None, transport=None):
        grant = self._grants.get(name)
        if name != "discover" and grant is None:
            raise IntegrationError("capability_denied", "This MCP server tool lacks a matching grant")
        if name == "discover" and (type(args) is not dict or args):
            raise IntegrationError("invalid_arguments", "MCP discovery takes no arguments")
        try:
            client = MCPClient(self.endpoint, transport if transport is not None else PublicHTTP(),
                               token=credential, protocol=self.protocol)
        except ValueError:
            raise IntegrationError("invalid_credential", "The scoped MCP bearer credential is invalid") from None
        try:
            if grant is None:
                return await client.discover(grants=self._grants.values())
            return await client.call(grant.name, args, grant=grant)
        except MCPError as error:
            raise IntegrationError(error.code, str(error)) from None


def build_mcp(config):
    """Build a reviewed endpoint adapter without contacting the server."""
    if type(config) is not dict or not {"endpoint"} <= config.keys() <= {"endpoint", "protocol", "tools"}:
        raise IntegrationError("invalid_config", "An MCP endpoint, protocol and reviewed tool grants are required")
    protocol = config.get("protocol", LEGACY[0])
    if type(protocol) is not str or protocol not in PROTOCOLS:
        raise IntegrationError("invalid_config", "Unsupported MCP protocol revision")
    try:
        endpoint = config["endpoint"]
        return MCPAdapter(endpoint, protocol, _grants(config.get("tools", []), protocol=protocol))
    except ValueError as error:
        raise IntegrationError("invalid_config", str(error)) from None
