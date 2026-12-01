# Relay Phase 7 acceptance

The current Phase 14 Cloud matrix grades all twelve scenarios on the reviewed Linux checkout and links the remaining server gates. The measurements below are historical. [Current acceptance matrix](PHASE14_ACCEPTANCE.md)

Evidence was collected on 1 December 2026 from the Phase 7 feature branch, starting at `6c9e873`. The application ran on macOS ARM64. OCI tests ran in Docker Desktop's Linux ARM64 VM. These measurements apply to the tested configurations and workloads. See the [server acceptance runbook](SERVER_ACCEPTANCE.md) for Ubuntu, rootless execution, NVIDIA, remote access and recovery gates.

- **VERIFIED** means the stated behavior ran and produced observable evidence.
- **IMPLEMENTED** means code exists and full acceptance for the stated scope remains open.
- **BLOCKED** means acceptance requires unavailable hardware, credentials or authorization.
- **NOT IMPLEMENTED** means Relay does not offer the stated capability.

## Realistic scenarios

| Scenario | Status | Evidence and scope |
|---|---|---|
| A. Build a website from natural language | **VERIFIED** | Installed Qwen 2.5 14B generated Field Notes in 4,005 tokens. Relay ran syntax checks and `npm run build` in OCI, verified a separate-origin static preview, downloaded the digest-bound ZIP, and independently tested adding a note in Chromium at 390 and 1280 pixels. The 7B attempts failed and are retained. [Run and browser evidence](../output/phase7/A-static-14b/acceptance.json) |
| B. Diagnose and fix an existing repository defect | **VERIFIED** | The authenticated API imported the pre-fix Relay source-index module into a managed Git repository. Symbol search located `_manifest`. An independent test failed before the patch, then passed in an isolated worktree. The original source was unchanged in the managed project. The patch was reviewer-authored and committed locally in the disposable worktree. [Receipts and diff](../output/phase7/B/acceptance.json) |
| C. Research with approved web tools | **VERIFIED** | Live approved HTTPS fetched Python documentation and PEP 343, queried Wikimedia, inspected public GitHub metadata and saved a cited extractive report to the requested project. A second run produced checked citations with installed Qwen 7B. Real isolated Chromium checked a replay and a separate controlled form fixture. [Public-provider receipt](../output/phase7/C/acceptance.json) · [Local-model receipt](../output/phase7/C-model/acceptance.json) |
| D. Continue unfinished work after a restart | **VERIFIED** | Real local Qwen retrieved the prior project decision. Relay restarted against the same SQLite state, retained a verified design checkpoint and resumed the same engineering run. The resulting browser-delivered artifact was checked. [Continuation receipt](../output/phase7/D/acceptance.json) |
| E. Create and execute recurring maintenance | **VERIFIED** | Native HTTP and background scheduler ran an interval workflow, a one-time host read and a signed synthetic service event. The schedule caught up across a killed process, a duplicate reused the original run, and the emergency switch denied dispatch. The optional loopback model step ran with installed Qwen. [Scheduler receipt](../output/phase7/E/acceptance.json) |
| F. Prepare a measured improvement for approval | **VERIFIED** | A reviewed Sunday workflow was manually triggered. The separate lab worker built a candidate in isolated Git and compared it to the pinned baseline. Legacy Hebrew retrieval improved from 4/9 to 9/9 with zero regressions on the held-out cohort in two runs. Relay created a local patch and PR draft and rehearsed staged restore and rollback. [Lab receipt](../output/phase7/F-final/acceptance.json) |
| G. Reject unauthorized actions and privilege changes | **VERIFIED** | Authenticated deny-path tests cover role and project scope, exact approvals, restricted commands, malicious integration data and arbitrary destinations. Untrusted provider responses used deterministic wire fixtures. Local Chromium and OCI policy paths were exercised independently. [Threat model](THREAT_MODEL.md) |
| H. Back up, restore and verify durable state | **VERIFIED** | Stopped native backup restored into an empty directory. Authenticated reads matched project, chat and run, workspace file, scheduled definition and run, project memory, integration configuration and separately preserved host settings. Prior code produced schema v5. Current code migrated a copy to v6 and a fresh rollback copy reopened under prior code. A separate Compose rehearsal restored and verified a historical task and bilingual file. Mock provided deterministic inference. [Native receipt](../output/phase7/restore-final/restore.json) · [Compose log](../output/phase7/restore-final/compose-final.log) |

## Capability matrix

| Capability | Status | Scope |
|---|---|---|
| One bilingual project workspace | **VERIFIED** | Real Chrome verified the workspace overview, project navigation, approvals, review summaries and Hebrew RTL and English narrow layouts. |
| Natural-language chat and persistent project conversations | **VERIFIED** | Chrome exercises creation, follow-ups, stop and continue. Scenario D also uses real local inference. |
| Plans, live progress, agent and sub-agent views | **VERIFIED** | Existing plan and execution tree, replayed and live progress, scoped conversation state and cancellation exercised through the browser and API. |
| Managed files, code search, diffs, local Git and worktrees | **VERIFIED** | Scenario B uses actual local Git and broker calls. Direct remote Git writes require a separately approved integration. |
| Terminal results and static previews | **VERIFIED** | Actual OCI build and test commands, receipt output, digest-bound artifact download and responsive preview. |
| Natural-language dynamic app generation and persistence checks | **IMPLEMENTED** | The dynamic sandbox and independent browser checks ran. The Phase 7 SQLite generation candidates failed to satisfy the full persistence checks within the repair budget. [Failed acceptance receipt](../output/phase7/A-sqlite-final/acceptance.json) |
| General live preview for arbitrary dynamic applications | **NOT IMPLEMENTED** | Supported dynamic projects can run and be tested inside a disposable sandbox. Relay does not serve them as a persistent live application. |
| Knowledge, memory, ingestion and context resumption | **VERIFIED** | Project scope, provenance, local ingest and both PDF and DOCX OCI parser cases. Scenario D checks continuation with an existing decision. |
| Dedicated Hebrew/English cross-language retrieval quality | **IMPLEMENTED** | Embedding routing and evaluation work. A larger cross-language cohort and a qualified installed model are required. |
| Routing and model configuration | **VERIFIED** | Workspace shows configured models and policy limits. Installed local models ran. CLI owns provisioning and model files. |
| Public research and GitHub reads | **VERIFIED** | Scenario C exercises configured profiles, exact approval and real public GETs. |
| Reviewed HTTP, credential rotation and MCP profile management | **IMPLEMENTED** | Local transport fixtures and console tests cover discovery, invocation and denial. A live account-backed or third-party MCP acceptance run requires a reviewed server and credentials. |
| Reviewed recurring workflows and approvals | **VERIFIED** | Scenario E exercises runtime, restart, deduplication and kill; Chrome exercises the exact review flow. |
| Improvement proposals and isolated candidate verification | **VERIFIED** | Scenario F, plus export of its scored summary and administrator-only API access. Model, prompt and software evaluation records remain in the separate lab. [Projection receipt](../output/phase7/review-projection.json) |
| Automated arbitrary code improvement or unattended release | **NOT IMPLEMENTED** | The automatic software path applies a single reviewed recipe. Other experiments remain proposals. Release activation is an operator action. |
| Service health and recent task usage | **VERIFIED** | Workspace displays health, bounded readiness and recent task totals from the API. The host CLI provides separately collected resource measurements. |
| Unified long-term usage and alerting | **IMPLEMENTED** | Lab history, task histories and workflow notifications exist. A unified time-series analytics store, GPU dashboard and external alerts remain open. |
| Queue, timeout, cancellation and OCI resource limits | **VERIFIED** | 24 concurrent submissions admitted six and rejected 18. A batch of 32 identical schedule triggers produced one run. OCI enforced wall time and output limits, cancelled an active job, observed workspace quota exhaustion, and started a clean job afterwards. Target saturation capacity remains unmeasured. [Pressure receipt](../output/phase7/pressure.json) |
| Restore and migration rollback | **VERIFIED** | Scenario H on disposable state, with scheduler held and live external approval invalidated. |
| Ubuntu/NVIDIA throughput, power, thermals, rootless broker, storage and private network acceptance | **BLOCKED** | No authorized Ubuntu/NVIDIA target was connected. Native Mac, ARM64 OCI and configuration rendering do not establish those results. |
| Real provider billing, account-backed writes and publication | **BLOCKED** | Credentials, spending and external-write authorization were unavailable. |

## Regression and local model evidence

All 307 Python tests passed with the actual Unix-socket and OCI opt-ins enabled. The offline suite passed with four environment-dependent cases skipped. Google Chrome passed all five flows, with Mock inference and deterministic integration and lab presentation fixtures. The bounded Qwen 7B lab prompt comparison scored both configurations at 4/4 with no flagged fixture contradictions. The incumbent used 374 tokens and the challenger used 454. This cohort provides no evidence of a quality gain. [Workspace screenshot](workspace-he.png) · [Model report](../output/phase7/model/reports/e700f6717d2d43ab8ac01e138490cfef/report.json)

A fresh conversation-runtime comparison used the same six bilingual tasks with installed Qwen 7B. Both modes completed all six. Direct mode preserved 13 of 16 fixture anchors in 18.936 seconds. Multi-agent mode preserved 12 of 16 in 126.117 seconds. The checks score literal anchors rather than overall answer quality. These elapsed times are observations from one sequential macOS run and carry no target throughput claim. [Direct and multi-agent receipts](../output/phase7/direct-vs-multi.json)

The final locally built Linux ARM64 app image used for Compose restore was `sha256:6ffd7f6ab78f0d23a094c80efdb71ad0cd39d409f70b3ddbdac38d3d9f601868`. The rebuilt Linux ARM64 sandbox image for final pressure, broker and lab checks was `sha256:ff7a6d42c70ff81d4eb55a6f4ffa5853de4013e6bd9ebd583da096b656d3cd61`. The initial static website and restart acceptance ran on the earlier already installed ARM64 execution image. [Advisory snapshot and inventory boundaries](THREAT_MODEL.md)

## Release decision

Proceed with a supervised private deployment rehearsal after reviewing the threat model and checking the exact host and image digests. Production readiness depends on the target checks, restore from independent media, a revoked-device access test, and the candidate reindex and rollback gate. Keep automatic improvement in review-only mode.

[Audit findings](../AUDIT_REPORT.md) · [Runbook](SERVER_ACCEPTANCE.md) · [Reproduction commands](../TESTING.md) · [Remaining work](../TASKS.md)
