# Development contract for phases 8–14

This contract applies at the start, review and handoff of each phase from 8 through 14. Phase 8 establishes the engineering baseline. The operator supplies the scope of each subsequent phase. The next engineer can resume from the [current checkpoint](NEXT_ITERATION_STATUS.md) and the [validation backlog](VALIDATION_BACKLOG.md).

## Start from an identifiable baseline

1. Work exclusively in the selected remote Codex Cloud checkout. Check the repository identity, remote ref, full HEAD, branch and worktree status before editing. Start a feature branch. Preserve user edits and verify old paths and stored-data compatibility before removing anything.
2. Read AGENTS.md, the checkpoint, backlog, relevant architecture and historical acceptance reports. Inspect the normal application entry point, current implementation, fixtures, privileges and tests for the requested change.
3. Record the capability, actor, inputs, observable outcome, acceptance threshold, test tier and dependencies before implementation. Include a denial, interruption, retry, migration or rollback case when the change touches that behavior. Identify who authors the work and who grades it.
4. Establish the existing result on the base revision. Preserve the original failure if a comparison later changes. For an incorrect or version-specific test, reproduce the cause and demonstrate that a deliberately invalid outcome still fails.

## Run independent gates

| Gate | What earns a pass |
|---|---|
| Unit | The assigned deterministic component tests run successfully offline. Discovery accounts for every test. |
| Integration | The assigned service, storage, API, transport and process tests satisfy their assertions against disposable state. Identify simulated adapters and any optional checks skipped. |
| Container | A disposable Compose project preserves the authenticated task digest after replacement and through a fresh-volume restore. Record the tested image. Separately record whether all three immutable execution-image cases actually run on a supported broker. |
| Browser | All registered browser scenarios complete against the disposable Relay server with synthetic role credentials. Name the actual browser and provider. |
| Real model | A named, installed model at a trusted loopback endpoint supplies the output. Run the predeclared task and score the result independently. Record model identity, configuration, actual calls and outcome. An unavailable model leaves this gate open. |

Start with the same checkout and dependency lock used for the change. Separate test failures from missing prerequisites. A skipped test needs a named gate and a reproduction command. Keep all failed attempts that bear on the acceptance decision. Never drop a case, increase a quality tolerance, grant a permission or switch providers to report a pass. Update criteria only through a documented review of the intended behavior. [Test commands](../TESTING.md)

## Record reproducible, sanitized evidence

For each claim record the full tested commit, working-tree state, date, environment and tool versions, model/provider configuration, fixture class, command and result. Record counts and skips where applicable, or an explicit blocker and the command to retry. A model-quality result also needs the workload or cohort version and comparable settings. A scored engineering claim requires independent checks against the delivered artifact. If a human or Codex wrote the patch, record that fact separately from what Relay executed.

Use a reviewed commit for the verification run. Write receipts under ignored `output/` or a private temporary directory. Inspect the structured fields and copy only sanitized summaries into `docs/validation/`. Commit evidence in a subsequent checkpoint pointing to the tested commit. Treat logs, screenshots, authorization headers, inputs, model text, datasets, environment dumps and database files as private by default. Keep private ground truth and scoring outside the candidate and CI. Public synthetic fixtures can exercise the harness. Only a comparable independently held-out cohort can support a generalization claim.

## Classify a capability at the tested scope

| Status | Required evidence |
|---|---|
| VERIFIED | The named actor and configuration met the stated criterion on the recorded revision. Scope the claim to those conditions. |
| IMPLEMENTED_NOT_VERIFIED | The entry point exists and the required end-to-end observation is still pending. Name the missing observation. |
| BLOCKED | An identified environmental prerequisite, resource or authorization prevents the check. Record the prerequisite and exact next check. |
| FAILED | The check ran and missed its criterion, or a regression prevents the feature from working. Record the failing observation and keep the regression case. |
| NOT_IMPLEMENTED | The requested behavior has no functioning implementation path. Identify the missing boundary or component. |

Attach status to a specific claim. A verified Mock scheduler, a verified browser interaction and a blocked real-model run can coexist. Implementation gaps belong in the backlog with an explicit description. Historical evidence retains its original revision, environment and actor.

## Preserve the review boundary

Use project-scoped, temporary state with unique service credentials for every run. PR jobs receive read-only repository access and synthetic inputs. Keep CI off production hosts. Keep private evaluation sets, weights, secrets and live settings outside the checkout and image context. Run the tracked-input check before review. It checks reserved paths and filenames. Review content separately for misplaced sensitive data.

Run paid inference, downloads of large models, external transfers, production changes and deployment only with explicit operator authorization for that action. Never move a blocked gate to the operator's Mac. Record a Cloud rerun recipe, existing immutable image and installed model requirements as applicable. Application code controls execution edges, registered tools define capabilities, and the operator controls approvals.

## Handoff at every phase boundary

The operator keeps `main` as the only permanent branch. Use temporary Cloud feature branches for work in progress. When consolidation and publication are authorized, verify each branch tip is included in `main`, push the final commits there, remove fully integrated temporary branches and compare the remaining local and remote refs.

Before committing, run the offline suite and all affected available gates. Update the checkpoint with base and tested revision, work completed, receipts, failures and blockers, authorship, data compatibility, and the first reproducible next step. Update the backlog for changed capabilities and measurable architectural limits. Keep the project index documents consistent. Review the staged diff and tracked-input guard, then prepare a scoped feature-branch commit. Push, merge and release only on the operator's instruction.
