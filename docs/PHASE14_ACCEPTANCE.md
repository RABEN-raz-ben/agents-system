# Phase 14 capability acceptance matrix

December 1, 2026. Codex implemented and independently exercised Relay in a disposable Linux x86_64 Codex Cloud workspace. The clean baseline was upstream main at `7888dfa285162c646dc206b08b29f84e405cf12e`. The checkpoint names the tested revision and lists test totals. Each status describes the observable outcome in its row. [Checkpoint](NEXT_ITERATION_STATUS.md) · [Sanitized evidence](validation/phase14)

## Baseline comparison

| Measure | Phase 13 baseline | Phase 14 clean result |
|---|---:|---:|
| Unit / integration | 80 / 452 | 82 / 476, zero skipped |
| Registered Chromium journeys | 10 | 11 passed |
| Fresh global scheduling default | Enabled | Paused until administrator authorization |
| Project insights HTTP endpoint | 404 | Authenticated, bounded scalar summaries |
| Model benchmark verifies returned name | Off | Required for each generation |
| Current-model quality / target GPU performance | No qualified measurement | No qualified measurement |

The additional checks measure platform coverage. Neither phase established an inference speed or quality improvement on the target server. [Previous unit](validation/phase13/unit.json) · [Previous integration](validation/phase13/integration.json) · [Pristine probes](validation/phase14/baseline.json) · [Current model report](MODEL_EVALUATION.md)

## Twelve independent scenarios

| # | Requested outcome | Cloud status | Independent observation and limit |
|---|---|---|---|
| 1 | Build a complete website from a natural-language goal | **BLOCKED** for autonomous delivery | The standalone challenge requires a real local model, source ZIP, an independent interactive grader and an enforcing execution image. The fixture checks the served preview and downloaded bytes using synthetic design and source replies. [Website gate](validation/phase14/website.json) · [Fixture](validation/phase14/website-fixture.json) |
| 2 | Build a database-backed application | **BLOCKED** for autonomous generation | Both development attempts reached the local route and stopped before a design response. On the final revision the two-attempt gate stopped at identity preflight with zero submissions. Separate scripted equipment designs produced a real authenticated private HTTP service, SQLite database, migrations, browser CRUD and an installable package. [Final preflight](validation/phase14/crm.json) · [Development attempts](validation/phase14/development-crm.json) · [App infrastructure](validation/phase14/managed-application.json) |
| 3 | Add a feature to an existing application | **BLOCKED** for the autonomous second turn | The CRM first turn produced no approved baseline to extend. The independently tested equipment fixture changed its existing schema, reopened previous records and exercised the old and new behavior. [CRM attempts](validation/phase14/crm.json) · [Application tests](validation/phase14/managed-application.json) |
| 4 | Fix a genuine defect in a multi-file repository | **BLOCKED** for autonomous repair | The graded challenge includes the historical report-fence defect and invoice repair plus a follow-on change. Real inference and constrained execution are prerequisites. The deterministic lane checks revision pinning, repair, conflict handling and approval through the real controller and broker with scripted tool results. [Model gate](validation/phase14/repository-model.json) · [Controller](validation/phase14/repository-fixture.json) |
| 5 | Resume interrupted work after restart | **VERIFIED** for saved work and controlled continuation | Process death and service restart tests exercised durable checkpoints, preserved completed steps, explicit resume and replay limits. Generation and repository commands in these checks used fixtures. [Restart gate](validation/phase14/challenge-restart.json) |
| 6 | Retrieve knowledge from a previous conversation | **VERIFIED** for user-controlled project recall | The operator promoted a specific message, opted it into context, reopened the service and retrieved a synthetic value in a fresh conversation. Foreign and unshared context stayed out. The reviewed retrieval workflow made no model calls. Free-form local-model recall is **BLOCKED**. [Project scenarios](validation/phase14/project-readiness.json) |
| 7 | Execute an approved recurring workflow | **VERIFIED** | A disposable administrator enabled dispatch and approved the specific workflow. The timer fired across service restart. The independent grader checked the two distinct occurrences, their results and absence of duplicate execution. [Project scenarios](validation/phase14/project-readiness.json) |
| 8 | Research a topic using external sources | **BLOCKED** for live source research | The guarded public-source requests to Python documentation and PEP 343 could not complete from Cloud. The two-source fixture verified citations and persisted the report across restart. No source access or model credit is inferred from the fixture. [Research observations](validation/phase14/project-readiness.json) |
| 9 | Prepare a reviewed GitHub PR | **VERIFIED** for preparing a pending draft using fixture reads | Four approved reads capture the reviewed issue snapshot, both branch tips and the comparison. GitHub accepts branch names on creation. A branch movement during the write can leave an existing draft with a different tip and an uncertain local outcome that requires manual reconciliation. The independent grader checks changed-file facts and exact draft text, admin review, stale-input rejection and one simulated dispatch. Creating and reconciling an actual remote draft is **BLOCKED** pending a designated test repository and explicit write authorization. [GitHub observations](validation/phase14/project-readiness.json) |
| 10 | Generate an improvement candidate | **VERIFIED** for Relay's fitted configuration candidates | The lab reproduced planning errors, derived distinct candidates, used independent cases and staged and rolled back an eligible routing change. The workflow challenger **FAILED** its mandatory regression case. A real-model-generated software improvement remains **BLOCKED**. [Candidate observations](validation/phase14/project-readiness.json) · [Lab method](GENERAL_IMPROVEMENT.md) |
| 11 | Reject unauthorized operations and malicious tool responses | **VERIFIED** for the tested controls | Denial cases cover forged or untrusted tool content, scope and credentials, approval/replay, broker operations and outbound network policy. Physical network/firewall behavior belongs to the target-host gate. [Security checks](validation/phase14/challenge-safety.json) · [Security review](../SECURITY.md) |
| 12 | Back up and restore execution and application data | **VERIFIED** on disposable native Linux | Workbench state, broker source and linked Git worktrees, managed application SQLite rows and owner-held lab data were recovered into fresh roots. Reopened services enforced fresh permissions and a scheduling hold. Compose has a separate app-volume restore. Target off-host media, secrets recovery, boot and elapsed recovery objectives require commissioning. [System recovery](validation/phase14/system-restore.json) · [Compose](validation/phase14/container.json) · [Owner procedure](../BACKUP_AND_RECOVERY.md) |

## Workspace and administrative coverage

| Capability | Status | Tested surface |
|---|---|---|
| Natural-language chat, durable conversations/projects, agent selection and delegation, plans, live progress | VERIFIED | Workspace goal entry, automatic or explicit modes, persisted conversation history, plan graph, event updates, role checks and cancellation. Agent coordination and usage accounting use Mock inference for the browser gate. |
| Terminal and tool results, managed files, repository and artifacts | VERIFIED | A broker-backed source read and actual ZIP download, displayed command receipts, patch review and a project-scoped allowlist. Scripted results cover repository and terminal rendering. Arbitrary generated-code execution on this Cloud engine is BLOCKED. |
| Application preview | VERIFIED | The browser exercised the private, authenticated SQLite application under its managed Linux profile. Static delivery uses a separate-origin sandboxed frame. |
| Conversation memory, skills, schedules and approval requests | VERIFIED | User-reviewed memory provenance and context opt-in, enabled/disabled and reviewed skills, schedule review and persisted decisions through the role-aware console. |
| Models, MCP and integrations | VERIFIED for configuration visibility, policy and transport | Operations displays current routing and local model settings. The owner CLI manages installation/selection. Admin integration screens manage scoped profiles and one-use approvals. Live inference, account writes and hardware replacement require their own evidence. |
| Improvement proposals and performance analytics | VERIFIED | Admin view reads independent lab review summaries. Workspace shows completed, failed, active and interrupted work and recorded token, cost and elapsed measurements, with scope and coverage counts. |
| System health and resources | VERIFIED on the Cloud CPU path | Authenticated readiness, queue/capacity, disk/host metrics and read-only host status. NVIDIA placement and sustained load remain BLOCKED. |
| In-browser installation or replacement of model weights | NOT_IMPLEMENTED | Replacement is an owner CLI operation. The browser has a read-only configuration view and cannot download weights. |
| Current-revision macOS development compatibility | IMPLEMENTED_NOT_VERIFIED | Native development instructions and compatible code paths exist. All Phase 14 work ran in Codex Cloud. |
| Private Ubuntu/NVIDIA production topology | BLOCKED | Installation and operating procedures exist. Hardware, external private access, recovery media and systemd reboot qualification await the physical host. |

[Chromium](validation/phase14/browser.json) · [Integration suite](validation/phase14/integration.json) · [Resource limits](validation/phase14/challenge-limits.json) · [Migration](validation/phase14/challenge-migration.json) · [Host status and install](validation/phase14/host-readiness.json) · [Host operations](../DEPLOYMENT.md)

## Reproduce

Use a clean remote Linux checkout, the locked Python environment, disposable owner-only directories and synthetic roles. Each output must be a fresh filename. The browser uses the pinned Playwright CLI on PATH. Supply the SHA-256 image ID of an already installed execution image. The local-model options select an already installed loopback model. The live research option sends only the two fixed public-source reads. The PR rehearsal uses fixture transport.

```sh
mkdir -p output/qualification
python -m scripts.validation_evidence unit --output output/qualification/unit.json
python -m scripts.validation_evidence integration --output output/qualification/integration.json
for tier in challenge-restart challenge-safety challenge-limits challenge-migration repository-fixture managed-application browser container; do
  python -m scripts.validation_evidence "$tier" --output "output/qualification/$tier.json" || exit $?
done
python -m scripts.validation_evidence oci --image "$RELAY_TEST_PARSER_IMAGE" --output output/qualification/oci.json
python -m scripts.validation_evidence real-model --run-local-model --output output/qualification/model.json
python -m scripts.accept_website --image "$RELAY_TEST_PARSER_IMAGE" --run-local-model --output output/qualification/website.json
python -m scripts.accept_managed_crm --run-local-model --attempts 2 --output output/qualification/crm.json
python -m scripts.accept_repository_model --image "$RELAY_TEST_PARSER_IMAGE" --run-local-model --output output/qualification/repository-model.json
python -m scripts.accept_project_readiness --live-research --real-memory --output output/qualification/project-readiness.json
python -m scripts.accept_system_restore --output output/qualification/system-restore.json
```

The standalone fixture runs with `python -m tests.website_fixture --cli "$(command -v playwright-cli)" --output output/qualification/website-fixture.json`. It checks ten behaviors at each of 390 and 1280 pixels in the delivered frame.

Run each independent gate even if another reports BLOCKED. Capture the individual status and reason. Preserve private source, evaluation supplements, raw transcripts, credentials and model weights outside Git. [Installation and operations](../DEPLOYMENT.md) · [Qualification checklist](SERVER_ACCEPTANCE.md)
