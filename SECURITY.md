# Security model

Relay is a private, single-owner workbench. An administrator controls the OS, environment, application code and local inference endpoint. Local users who can read that account's data or edit its profiles are inside the trust boundary.

| Credential | Access |
|---|---|
| Viewer | Read job prompts, output, events, agents, configuration summaries and process metrics across this personal workspace |
| Operator | Viewer capabilities plus tasks, full task exports, project conversations, progress streams, cancellation and resume, knowledge and files, recipes, requests for deletion and scoped integration actions |
| Admin | Operator capabilities plus audit review, approval decisions, confirmed terminal task, knowledge and recipe deletion, integration administration and rotation |

The operator and admin act for the same owner. Projects organize that owner's work and retrieval context. Use separate installations and OS accounts for different people or data owners. A viewer can read shared knowledge that appears in a task result. Private and agent-scoped notes stay out of the shared team synthesis.

## Ingress and credentials

Use the generated .env locally with mode 0600. Role keys are independent random bearer credentials. Rotate a compromised key in .env and restart (recreate the container if applicable). The browser keeps its key in JS memory. Requests use Authorization headers. The API returns no role keys or provider credentials. The console loads same-origin scripts, styles and images. Trusted code writes text nodes for model output. A restrictive CSP, no CORS grants, origin checks on browser mutations and an authenticated schema protect browser entry points. The API enforces input, body, rate and worker limits. Failed authentication and successful traffic have separate per-peer limits. Behind Tailscale Serve clients may share the proxy's peer address.

The native launcher listens on 127.0.0.1. Docker publishes only on host loopback and uses a non-root application UID, read-only image, limited CPU/memory, dropped capabilities and a dedicated data volume. Developer and container processes have no Docker socket mount. Only the optional model service receives the GPU. Linux namespaces isolate the application container. Individual agents are data and trusted Python execution paths within a single process. Do not install arbitrary plugins or untrusted Python in that process.

The native configuration loader rejects a group- or world-accessible credential file, links and duplicate entries. Setup can restore private permissions on an existing regular file and validates three distinct keys. Behind a TLS-terminating private proxy, retain the original Host header and use a modern browser that supplies same-origin fetch metadata. A live tailnet access test remains required. [Ingress and installation regression evidence](AUDIT_REPORT.md)

API authentication uses the same route-relative path as Starlette, including ASGI mounts and configured path prefixes. Session metadata exposes only the origin of a configured external provider. The owner terminal displays the complete destination before approval. [Current regression evidence](STATUS.md)

## Tools and inference

Model output is untrusted. The conversation model may propose a versioned tool call to search shared notes. The runtime supplies the project, role and grant separately. The registry rejects unknown tools, malformed arguments, additional fields and denied capabilities. A model cannot add graph edges or change approval policy. The search returns at most five excerpts, each with at most 640 content characters, and excludes private, agent-scoped and other-project notes. Receipts link to audit metadata without recording query arguments or response bodies in the audit table. Checkpoints can contain excerpts. Only replay-safe reads are eligible for model dispatch.

Workspace file operations are human-operated, bound to a project root, and refuse traversal, links, special files and overwrite. Approvals bind to an exact file identity and digest, expire after ten minutes and can be consumed once. The host administrator controls the workspace directory. Verify restored files and request a fresh deletion approval after moving a database to another machine.

Untrusted documents and prior replies can still influence factual answers. Always review consequential conclusions. An agent's proposed infrastructure change has no execution capability. External inference requires a separate interactive owner command, the displayed exact payload, an explicit spending ceiling and one-time confirmation. Regular tasks authorize zero external spend and zero external transfers. Unknown usage and interrupted requests consume their conservative reservation. A client-side estimate depends on server tokenization and configured prices. Use provider-side billing limits if enabling this optional command.

Trust only locally controlled model services. For Ollama set OLLAMA_NO_CLOUD=1, select locally installed weights, and keep the inference port private. A loopback proxy administered by someone else can forward traffic. The optional container model service uses an internal network. The app's console bridge permits host access to its loopback-published port. Native and container privacy controls depend on trusted application code; use host egress policy when network isolation is required.

## Engineering execution boundary

Only the optional host broker can invoke the local OCI engine. A private owner-only Unix socket carries bounded typed messages. The application container has neither an engine mount nor a broker mount in the default Compose deployment. Linux engines must attest rootless cgroup v2 operation. Docker Desktop supplies the tested Linux VM boundary on macOS. Docker images are provisioned by the owner and pinned by immutable IDs. The broker verifies client arguments, image identity and OCI configuration before transferring source, and checks actual resource limits inside the guest. [Docker run options](https://docs.docker.com/reference/cli/docker/container/run/) · [Docker rootless mode](https://docs.docker.com/engine/security/rootless/)

Execution has a network-none namespace, read-only root, read-only-to-backend staged source, zero capabilities, non-root UIDs, a minimal fixed environment, seccomp, one CPU, a 768 MiB memory limit, a 128 process limit and 24 MiB and 64 MiB tmpfs limits for source and scratch. The browser driver runs as UID 65532. Dynamic servers run as UID 65533 from a writable copy in private scratch, on the same isolated loopback. Relative runtime writes and databases stay in that copy. The broker enforces execution deadlines, a 64 KiB combined command output limit, and bounded artifact reads under approved paths. Sandbox startup, attestation or cleanup failure fails closed. [Runtime and approval details](docs/ENGINEERING.md)

Model actions can propose source and browser assertions. The broker validates them and operates on an isolated candidate. Owner source uses revision-bound updates and administrator-confirmed imports and Git mutations. Approved dependency transfers name one HTTPS wheel and SHA-256 on the allowed public file host. The sandbox installs only those bytes offline. Browser content, source instructions and command logs remain untrusted and are rendered as text in the Relay console. Static previews serve through an opaque iframe on a separate loopback origin. Delivery links contain short-lived capability tokens. Protect the broker's data separately from Relay SQLite. Preview tests cover cross-origin fetch and navigation denial; process isolation depends on the host kernel and trusted engine.

## Integration trust boundary

Administrators configure a finite set of project profiles. Relay distinguishes reads, reversible writes, external communications, destructive actions and production actions. Every invocation requires an exact single-use decision from an administrator, including discovery and searches. A request exposes its arguments and destinations before approval. Startup and profile changes invalidate pending requests. An approval already claimed can finish with its captured configuration. Investigate uncertain remote effects before submitting a fresh request. Models have no direct integration grants.

Only the trusted app transport can dial declared public HTTPS origins. It rejects internal, metadata and special-use addresses, ambiguous authorities and DNS replies containing any forbidden address. Socket connection uses the pinned IP. Host and SNI retain the reviewed hostname for TLS validation. Redirects, proxies and remote-directed request headers are unavailable. Apply defense-in-depth firewall rules on the deployment host, especially for networks with private services on publicly allocated address ranges.

MCP tools are explicit per-server grants whose schema pins are checked again before invocation. A schema pin cannot attest to the remote implementation. Repository files, MCP results and documents are data. Keep remote instructions out of policy and present results as text. The Chromium job receives sanitized HTML through the trusted Unix broker. It runs in a networkless sandbox, and staged forms cannot submit to the original site.

The credential store uses owner-only local files and keeps only opaque references in SQLite. Credential records are separate from regular snapshots and broker archives. Full-disk encryption protects their contents at rest. Built-in adapters keep credentials in destination-specific headers, redact recognized secret fields and known credential forms from receipts, and avoid raw wire logging. A compromised application account or credentialed remote service can still expose its credential. Avoid passing secrets in URLs or tool arguments. [Integration guide](docs/INTEGRATIONS.md) · [MCP](docs/MCP.md)

## Persistence and audit

The database contains prompts, replies, document text, timestamps, plans, checkpoints, usage, approvals and audit events. Model keys live in the environment. Conversation routes require an operator or admin key and bind conversation and run IDs to the requested project. Progress streams use an Authorization header, a bounded connection count and event cursors. The audit table is local and can be modified by a database administrator. Data, model output, backup bundles and exported JSON are plaintext. Use FileVault or LUKS and encrypt removable or off-site backups. Keep the configuration and secrets in a separately protected backup. Limit storage at the volume/OS level for long-running use. Retention and tamper-evident logging are future work.

Confirmed task deletion is logical removal from the live database. Derived reports in other tasks, ID-only audit/lineage records, SQLite pages, backups and prior exports can survive it.

The workspace distinguishes project IDs by exact spelling, including on case-insensitive volumes. If an older installation used two spellings for the same directory, make a verified backup and review the historical files with the owner. The application cannot infer their original project. [Independent audit, findings M3 and M9](AUDIT_REPORT.md)

## Physical host and hybrid review

The systemd installation runs from root-owned release files. Only the administrator provisions weights or changes runtime settings. A private Ollama downloader temporarily has registry access and a weights volume after explicit operator confirmation. Inference containers have internal-only networks. The vLLM weights bind is read-only. The host owner CLI can hand off a completed task's first summary line to a paid provider after displaying the exact request, recipient and spend ceiling. Role keys are used only for the separate loopback lookup. Ordinary agent tasks still have zero external permission. [Operations and handoff commands](DEPLOYMENT.md) · [Model trust boundaries](MODEL_COMPATIBILITY.md)
