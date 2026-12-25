---
name: mcp-server-design
description: Use when designing, building, reviewing, or extending a Model Context Protocol server, including external API integrations, tools/resources/prompts, transports, input validation, auth, pagination, actionable errors, and safe dispatch surfaces. Always apply when the user mentions MCP server design, MCP builder, or agent integration tools.
capability: "mcp-server-design agent asset workflow"
side_effect_level: local_write
approval_required: false
requires_tools: "See asset body for tool requirements."
output_schema: "Markdown report or documented command output."
risk_class: medium
---

# MCP server design

## Use this skill when

- Creating or extending an MCP server that exposes this project to AI agents
- Adding tools, resources, or prompts
- Configuring `.cursor/mcp.example.json` / `.mcp.json`

## Procedure

1. Read the [MCP specification](https://modelcontextprotocol.io/specification) and your SDK's docs.
2. Pick a clear, stable **server name** and a tool-naming scheme (`<scope>_<verb>`, e.g. `db_query`). Use only
   letters, digits and `-` in the server name: Antigravity CLI is reported to fail every prompt when a name
   contains a space ([issue 1494](https://github.com/google-antigravity/antigravity-cli/issues/1494)), and
   Gemini CLI warns that `_` can make its permission rules fail silently.
3. **Study the target API before designing tools.** Identify auth, rate limits, pagination,
   filtering, data models, write operations, and the workflows agents are expected to complete.
4. **Transport:** stdio when one client starts and owns the process. Streamable HTTP for a remote
   server, and for a local server that several clients share; then follow
   [Local HTTP servers](#local-http-servers). Pass secrets to the server via **environment
   variables**, never CLI args. Design for the current protocol: see
   [Protocol 2026-07-28](#protocol-2026-07-28).
5. **Tools** — validate every input with a schema (e.g. Zod / pydantic). Use clear,
   action-oriented names with a consistent prefix (for example `github_create_issue` or
   `notion_search_pages`). Balance comprehensive API coverage with workflow helpers: broad API
   coverage gives agents flexibility, while workflow tools are useful for frequent multi-step tasks.
6. **Context management:** keep tool descriptions concise, support filtering/pagination, and return
   focused data instead of unbounded raw API payloads. See
   [Client limits](#client-limits).
7. **Separate read from write.** Read-only tools are safe-by-default; **write/side-effecting tools**
   must require explicit confirmation (e.g. a `confirmed: true` flag and an allowlist of actions).
8. **Resources** — expose read-only context (status, schema, recent events) — **no secrets**.
9. **Prompts** — ship reusable prompt templates for common workflows where helpful.
10. On a downstream/dependency failure: return **structured diagnostics** with specific recovery
    suggestions; do not throw opaque errors.
11. Test tool handlers with mocked dependencies (no live side effects in unit tests).

## Protocol 2026-07-28

- **No handshake, no protocol session.** Each request carries its protocol version and client
  capabilities in `_meta`. Do not remember them from an earlier request.
- **Keep state behind a handle.** A tool that needs state returns an id, and later calls pass it as an
  argument. Check on every call that the caller may use that id.
- **Take the working folder as an argument,** and also an agent label that is used only for attribution;
  do not infer them from the process or the connection. The user identity for an access decision comes
  from the verified credential of each request, never from an argument.
- **Implement `server/discover`** (required) and answer an unsupported version with
  `UnsupportedProtocolVersionError` and the versions you support. Client and server names are
  self-reported: never base a security decision on them.
- **Older clients open with `initialize`.** Support both eras while your clients need it, and test both.
  A server for the new era only should name its supported versions in the error to `initialize`.
- **Ask the user through a result, not a server request.** `tools/call`, `resources/read` and
  `prompts/get` may return `resultType: "input_required"` with `inputRequests`, `requestState` or both. The
  client repeats the original request with a new id, `inputResponses` and the same `requestState`.
  - Ask only for input types that the client declared. Handle decline, cancel and no retry at all.
  - Do nothing irreversible before the answer has arrived.
  - Treat `requestState` as untrusted input. When it affects access or logic, protect its integrity with an
    HMAC or authenticated encryption, and refuse state that fails the check; encryption alone does not show
    a change. Put the user, the original request and a short expiry inside the protected part, and check
    each one on return. If a state may be used only once, enforce that on the server.
  - Never ask for passwords, keys or tokens in a form; use URL mode for those.
- **Do not build on deprecated features:**

  | Deprecated | Use instead |
  |---|---|
  | Roots | Tool arguments, resource URIs or server configuration |
  | Sampling | A direct call to the model provider |
  | Protocol logging | stderr on stdio; OpenTelemetry |
  | Dynamic Client Registration | Client ID Metadata Documents |
  | HTTP+SSE transport | Streamable HTTP |

## Local HTTP servers

A loopback address is not authentication: other local processes, and web pages through the browser,
can reach the port.

- Bind to `127.0.0.1`, never to all interfaces.
- Require a bearer on every MCP request, and refuse to start when none is configured.
- Check `Host`, `Origin` and the bearer before you read the body. Answer an invalid `Origin` with 403; a
  client that is not a browser may send none.
- For requests of protocol 2026-07-28 (an `initialize` client still follows its older version):
  - One endpoint, POST only. Ignore `Mcp-Session-Id` and `Last-Event-ID`; a server without older clients
    answers GET and DELETE with 405.
  - Require `MCP-Protocol-Version` and `Mcp-Method`, and `Mcp-Name` for `tools/call`, `resources/read` and
    `prompts/get`. Reject a value that differs from the body with 400 and a `HeaderMismatch` error.
  - A closed response stream means the request is cancelled: stop the work.

## stdio servers

- Write only protocol messages to stdout, one per line. Send every log line, banner and library
  message to stderr.
- Exit promptly when stdin closes; it is the only shutdown signal that works on every platform. Handle
  `SIGINT` and `SIGTERM` the same way on macOS and Linux.
- Save state while you work, not at exit. Claude Code, for example, forces the process to end within a
  fraction of a second: about 500 ms after `SIGINT` on macOS and Linux, 300 ms after it closes stdin
  on Windows.

## Work in every client

- **Build on tools and plain text.** Every essential workflow must work with tool calls and text results
  alone. Prompts, resource subscriptions, tasks, MCP Apps, sampling and roots are extras: many clients lack
  some of them, and the last two are deprecated.
- **Keep the tool list and the schemas stable while a client is connected.** Send
  `notifications/tools/list_changed` when they do change, but do not depend on it: Codex is reported to keep
  the old list in a running session ([issue 33266](https://github.com/openai/codex/issues/33266),
  [issue 37417](https://github.com/openai/codex/issues/37417)). In Codex 0.180.0 the refresh is an
  unfinished feature that is off by default. Tell the user to start a new session after such a change.
- **Make a repeated call safe.** A client can lose or reject the answer after the action ran, and the agent
  then tries again. Make a changing tool idempotent, or let the caller send a request key: the same key
  returns the first result, and the same key with other arguments is an error.
- **Keep the answer of a changing tool short.** Codex rejects a reply line over 8 MiB from a server that runs
  through its executor. A [change after 0.180.0](https://github.com/openai/codex/commit/e5704dc1557174665ce8721e68004e06707ae34c)
  fails only that call and warns that the action may already be done; before it, the connection closed.

## Client limits

Clients cut long text and stop slow calls. The numbers belong to the named client and change between versions, so check its
documentation before you rely on one.

- **Server instructions:** put the most important rules first and make the first 512 characters
  complete on their own (advice for Codex). Claude Code cuts instructions at 4,096 characters.
- **Tool descriptions:** put the words an agent would search for first. Claude Code cuts a description at
  4,096 characters, or 16,384 when tool search loads it, and searches only the shorter part.
- **Results:** page or filter before you reach the limit. Claude Code saves a text result to a file above
  25,000 tokens or 50,000 characters. Raise the limit for one tool with
  `_meta["anthropic/maxResultSizeChars"]` only when the output must be large.
- **Errors:** put the cause and the fix first. Claude Code removes the middle of a long `isError` text.
- **Structured results:** always put the same facts as plain text in `content`. The Antigravity desktop app
  2.12.2 was reported not to show the model a result that has only `structuredContent`
  ([issue 953](https://github.com/google-antigravity/antigravity-cli/issues/953)).
- **Time:** Antigravity stops a tool call after 180 seconds and a connection attempt after 300 seconds by
  default. For a longer job, send progress or document the `timeoutSeconds` value that users must set. That
  one value replaces both limits, so a small one can also stop a slow start.

## Safety checks

- No raw shell / file / network / arbitrary-code tools without an explicit approval policy.
- All tool inputs validated against a schema.
- Side-effecting tools gated behind confirmation + allowlist; destructive actions need a written
  authorization path. See [.agent/SAFETY.md](../../../.agent/SAFETY.md).

## Done criteria

- Tool list matches the published schemas; descriptions are accurate, action-oriented, and current.
- Tool outputs are paginated/filtered where needed and avoid oversized context dumps.
- Error responses include actionable next steps for auth, rate limits, validation, and missing data.
- Secrets only via env; never logged or returned in tool output.
- A shared HTTP server refuses a missing or wrong bearer, a wrong `Host` and a wrong `Origin`; tests show each.
- Tests cover each protocol era the server claims to support.
- A test repeats each changing call and shows that the action happens once.
- Build produces the server entrypoint referenced by your MCP config.
- An inventory/reference doc is regenerated when the tool set changes.

Sources: [discovery](https://modelcontextprotocol.io/specification/2026-07-28/server/discover),
[versioning](https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning),
[multi round-trip requests](https://modelcontextprotocol.io/specification/2026-07-28/basic/patterns/mrtr),
[Streamable HTTP](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http),
[stdio](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/stdio),
[deprecated features](https://modelcontextprotocol.io/specification/2026-07-28/deprecated),
[local server security](https://modelcontextprotocol.io/docs/2026-07-28/tutorials/security/local-server-security),
[Claude Code MCP](https://code.claude.com/docs/en/mcp), [Codex MCP](https://learn.chatgpt.com/docs/extend/mcp),
[Antigravity MCP](https://antigravity.google/docs/mcp/) and
[building servers for it](https://antigravity.google/docs/build-mcp-servers/),
[Gemini CLI MCP](https://geminicli.com/docs/tools/mcp-server/).

## Diagnosing an existing MCP integration

Discover the actual connected tool schema before choosing a call. For broad domains, use the
server's documented search/dispatch surface and bounded read-only health, job and error queries.
Trace one concrete failure from tool response to the owning service and stored state; distinguish
transport/auth failures from application errors and missing/queued results. Do not invent tools,
repair data, retry side effects or promote a localhost endpoint globally merely because it exists.
