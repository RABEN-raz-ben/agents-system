# MCP integrations

Install the `mcp` integration for one Relay project as an administrator. Use the fixed HTTPS URL of a Streamable HTTP server you have reviewed. If the server requires authentication, obtain an endpoint-specific bearer token from its operator and enter it in Relay's credential rotation field. Confirm the token has the least scope needed by the tools you intend to approve. Relay keeps it in the integration credential store. Saving a configuration disables the integration and clears its credential, so restore the credential and re-enable the integration after changing the server or a grant.

## Discover and review

Install with an empty tool list and the revision your server supports. The URL is illustrative.

```json
{
  "endpoint": "https://mcp.example.com/mcp",
  "protocol": "2025-11-25",
  "tools": []
}
```

Enable the integration, request `discover` with `{}`, and approve that request in the project. Relay queries the configured server for its capabilities and tool list. Each supported tool lists `schema_digest`, `input_schema_json` and, if present, `output_schema_json`. Review the endpoint, the operator's description of the actual side effects, and both schemas. The names, descriptions and schemas come from the remote server and should be treated as untrusted data.

Add each reviewed tool to the configuration. Use the remote `name`, choose a project-local `alias`, assign an `effect` based on what the tool can do, and paste the schema contents as JSON objects. Copy the exact `schema_digest` from discovery. Omitting `output_schema` or setting it to `null` is valid when the tool had no output schema.

```json
{
  "name": "echo",
  "alias": "reviewed_echo",
  "effect": "read",
  "input_schema": {
    "type": "object",
    "properties": {"text": {"type": "string", "maxLength": 200}},
    "required": ["text"],
    "additionalProperties": false
  },
  "output_schema": null,
  "schema_digest": "<copy from your discovery result>"
}
```

Valid effects are `read`, `reversible_write`, `external_communication`, `destructive` and `production`. Save and re-enable the integration. Request `tool.reviewed_echo` with `{"text":"hello"}` and review and approve that exact invocation. Relay sends the approved arguments to the configured server, where they are subject to its handling and retention. Each invocation rechecks the published schemas before sending arguments. If the schema pin changes, repeat discovery and review before replacing the grant.

## Compatibility and limits

- Relay supports the handshake-based `2025-11-25` (default), `2025-06-18` and `2025-03-26` revisions and the stateless `2026-07-28` revision. It uses the configured revision for the operation. [Handshake specification](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle), [stateless discovery specification](https://modelcontextprotocol.io/specification/2026-07-28/server/discover)
- The client accepts JSON and finite request-scoped SSE through the public HTTPS policy. It supports up to three tool-list pages, 32 listed tools, 128 KiB per response and a 12-second operation deadline. SSE resumption and persistent listening streams are outside this adapter. [Handshake transport](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports), [stateless transport](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http)
- Tool schemas use a bounded JSON Schema subset with declared types and fields, simple scalar constraints and bounded arrays. Relay rejects references, regular expressions, schema composition and remote-directed HTTP headers. It permits only declared fields even when `additionalProperties` is omitted. An unsupported schema is visible in discovery and cannot be granted.
- The client projects text and schema-validated structured data. Server instructions and execution annotations cannot confer permission. The adapter does not provide server-initiated sampling, elicitation, task extensions, local stdio, OAuth discovery or automatic installation.
- A schema pin detects changes to the published contract. A server can change its behavior under the same schema, so grant access only to a trusted operator and review each invocation. A timeout can leave the remote effect uncertain. Inspect the remote service before approving a retry.
