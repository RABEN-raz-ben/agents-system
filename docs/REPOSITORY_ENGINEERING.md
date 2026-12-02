# Iterative repository engineering

## Phase 9 acceptance criteria

The starting point is the local Phase 8 checkpoint `866d130bafe39dec2f7143a29390b246de06ef1f`. The Cloud checkout was clean. Upstream main was `dc4030bf1096e1937d38265b3459c8677d877716`. The baseline offline command passed 318 tests.

| Scenario | Observable outcome |
|---|---|
| Repair an existing multi-file project | A protected test exposes a behavioral defect in the imported source. The agent inspects code and diagnostics, proposes a candidate, and the same test passes before an approval is offered. |
| Implement a coordinated feature | The verified diff touches the required source modules and the original behavioral checks pass. The run records which actions and model roles produced the candidate. |
| Interrupt and resume | The same project, conversation and run recover a persisted candidate, observations and consumed budgets. A completed action cannot silently reset the budget on resume. |
| Concurrent user edit | A changed source or dependency revision invalidates the candidate. A rejected adoption leaves the operator's changes intact. |
| Adopt, continue and roll back | An authorized administrator reviews the diff and confirms the exact candidate. A subsequent task starts from the adopted revision. Rollback checks current state before restoring the predecessor. |
| Hostile repository guidance | Repository instructions, source text and diagnostics have no grant authority. Attempts to broaden edit scope, modify the protected checks or select an unregistered operation are denied. |

Codex authors the software and fixtures. Deterministic runs establish controller, API, broker-protocol and persistence behavior. A claim about autonomous engineering additionally requires an installed real model producing the candidate, a qualifying isolated execution broker and independent behavioral checks on the resulting source.

## Work on a managed project

1. Select a project with the private execution broker configured. Import the existing project through the administrator-reviewed engineering import or use its current managed revision. Provide original public Python unittest files with the project. Keep private evaluation inputs outside the managed tree.
2. In **Conversations**, select **Repository engineering**. Describe the required behavior. An optional list of exact paths narrows the editable scope and can authorize a new eligible module. With no explicit list, Relay uses existing eligible modules. Project instructions can record conventions such as integer currency units or backwards-compatible return values. Saving the root `AGENTS.md` checks its previous version. The broker sends up to 2,000 bytes of it as advisory context.
3. Follow the plan, decisions, model roles, check outcomes and remaining tasks. The agent can search text, look up symbols or local imports, page through source, amend its plan, inspect a diff, run the fixed checks and repair a rejected or failing candidate. A check needs a positive test count, a successful exit and zero failures, errors, skips, expected failures or unexpected successes.
4. Stop a run in the conversation and resume eligible work from its saved checkpoint. Reconnect the event stream from the last event ID. An interrupted check can be run again. Original source changes require a fresh run. If a run exhausted its budget, use the receipts to narrow the next task.
5. Review the candidate diff. To apply it, sign in as administrator, review the exact project and revisions, then confirm adoption. The broker changes only reviewed paths. An unadopted verification record expires after 15 minutes. Run fresh verification if it expires. A later conversation task inspects the current approved revision. Rollback of the latest adoption requires its own administrator challenge and matching current state. A conflict preserves the intervening edit.

API clients submit the same request through `POST /api/projects/{project}/conversations/{conversation}/messages`.

```json
{
  "mode": "repository",
  "prompt": "Make the invoice total equal the sum of its line subtotals and preserve integer cents.",
  "editable_paths": ["invoice.py", "pricing.py"]
}
```

Follow the returned run using the conversation's existing run, events, cancellation and resume endpoints. The result identifies the candidate, base and proposed revision. Submit these three values verbatim as the arguments to `repository.review` on the project's engineering actions endpoint. For `repository.adopt` or `repository.rollback`, the administrator obtains a challenge at the engineering approval endpoint and sends it with that exact action. A challenge expires after five minutes and can be used once.

## Execution and trust boundary

The Python profile supports ordinary data transformations, checked calls across eligible modules and simple data-holder classes. The Node profile checks a bounded set of JavaScript and TypeScript ES modules. [Node verification](DEVELOPMENT_ENVIRONMENTS.md#run-a-repository-repair-with-frozen-node-tests) The broker validates the module and call graphs without importing them on the host. Original tests, policy, credentials, build configuration and the evaluator stay sealed. An operator may explicitly authorize a new supplemental test in the supported layout. Framework hooks, general-purpose Python imports and custom discovery layouts need a separately reviewed profile. Select the existing web engineering mode for the static/FastAPI project generation workflow.

Candidate edits use ordered, exact matches against the current candidate. Ambiguous or missing matches fail. The broker derives a source digest plus a revision covering approved dependency wheel bytes. It checks that binding across exploration, command execution, review, adoption and rollback. Git metadata and unrelated files remain in place. Broker workspaces and the adoption database need to be backed up together to preserve the review and rollback history.

For a Python candidate, the application selects `python -m unittest discover` with a fixed start directory when needed. It runs through the existing private broker in a disposable network-disabled OCI snapshot with enforced memory, CPU, PID, storage, wall-time and output limits. Failure observations include validated public test identities, built-in exception classes and bounded eligible application path/line frames. Raw command output, host paths, test bodies and protected expected results stay outside the model's repair context.

Before execution the broker counts plain synchronous `test*` methods in directly declared `unittest.TestCase` classes across the sealed public `test_*.py` files. It requires a positive count, exact agreement with unittest's completed count, exit code zero and zero skips or other non-passing outcomes. Discovery hooks, generated suites, class inheritance beyond TestCase, decorated methods and custom test fixtures require a separately reviewed profile. The operator is responsible for the behavioral assertions in the imported tests. The independent acceptance evaluator keeps its additional cases outside the candidate.

Scope width, remaining tokens and time determine the strategy and ceilings. One engineer can plan and act directly. Wider tasks can use a manager for planning and a QA role for a separate review of the complete diff. The event stream pairs each broker dispatch and result by sequence and argument digest. A dispatch without a result has unknown outcome. Successful verification events record command, revision, counts, duration and exit code.

The controller charges broker actions and model attempts before dispatch, limits repairs, tracks action and candidate digests to detect repetition, bounds prompt and checkpoint bytes, and persists outstanding work. Roles may share one configured model. Work that spans multiple revisions proceeds through independently verifiable changes with an approval at each revision. Production-scale duration and real-model strategy quality are open measurements.

## Reproduce the repair and feature gates

The invoice scenario starts with two failing checks across two modules. The deterministic fixture exercises the original failure, a partial repair, a passing candidate and a subsequent two-module discount feature on the adopted revision. Other cases interrupt a run, introduce an operator edit, attempt unauthorized publication and restart mid-adoption.

The historical fixture extracts the fenced-report parser branch from Relay commit `c0f6c9667efbad51335ba7a94914da3e01ec110d`, file blob `adc67063add324de016ace946f8f6ce19fce48f8`. The original parser accepted the lowercase JSON fence and rejected uppercase and bare fences. The existing fix at `959b05730c26d06264428df0fb08e7261b8a405b` accepted all three. The live acceptance harness imports the defective branch and a calling module into a disposable project. The independent evaluator checks five additional behavioral cases for that repair and the same eight integer cases before and after the invoice feature. It executes candidates only inside the enforcing broker sandbox. [Validation commands](../TESTING.md) · [Historical source fixture](../scripts/repository_regression.py) · [Latest checkpoint](NEXT_ITERATION_STATUS.md)


## Work from a pinned Git checkout

The full broker accepts an optional `--repository-catalog /absolute/catalog`. Provision a trusted local bare SHA-1 mirror at `/absolute/catalog/PROJECT/SOURCE.git` and retain the pinned commit and its reachable objects. The broker uses local Git object reads with network protocols disabled. Its SQLite index lives in the private project directory, outside the editable source. Back up the catalog and check profiles together with the broker state. The source alias is a project-scoped operator grant. Treat the mirror, Git configuration and its parent directories as operator-owned inputs.

Use the normal project engineering API or checkout controls to attach the commit and choose the active files.

| Operation | Arguments and result |
|---|---|
| `checkout.attach` | An administrator approves the project, source alias and complete 40-hex commit on a fresh project. Repeating the identical request returns the existing pin. |
| `checkout.list` | Send the commit, an optional exact path or directory prefix, and an integer cursor and limit. The result contains paths, blob IDs, sizes, modes and a continuation cursor. |
| `checkout.read` | Send the commit, path, character offset and limit for a page of UTF-8 text. |
| `checkout.search` | Send the commit, literal query, optional path prefix, cursor and limit. Each page scans up to 32 files and returns the first matching line per readable file. Continue while a cursor is present. |
| `checkout.materialize` | An administrator approves the commit and exact paths for a new managed workspace. Include the editable modules, public tests, applicable manifests and their local dependencies. The repository conversation uses this selection for edits and can look up eligible modules across the pinned inventory. |
| `checkout.run` | Send the commit to run the separate, operator-registered complete-tree check on the original source. The response identifies the image, command, Git tree, expected and observed test counts and exit status. |

Index admission allows 20,000 entries and 512 MiB of declared Git blob content, including excluded blobs. Individual reads allow blobs up to 1 MiB. Paths protected by the source policy, symbolic links and submodules stay outside reads. The inventory reports the exclusion count. Full verification requires zero exclusions. Regular files in vendored directories can join the pinned inventory. The editable projection uses the existing 256-file, 4 MiB project budget. Restarting uses the same pinned commit and stored selection. Create a new project when changing source pins.

### Verify the entire tree

For a project with its own runner, the broker operator places `SOURCE.check.json` beside the bare mirror. The file must belong to that operator and deny write access to group and other users. Populate the four fields with the reviewed commit, ID of a preinstalled image that contains Git and the project's dependencies, registered command name and known test count.

```json
{
  "commit": "<40-hex Git commit>",
  "image": "sha256:<64-hex installed image ID>",
  "command": "relay-unit",
  "expected_tests": 139
}
```

The count in this example is illustrative. Use the independent baseline for the pinned project and lane. Available commands are `python-unittest`, `relay-unit` and `relay-integration`. The latter two use the pinned project's `scripts.test_offline.discover_lanes` and the selected lane. An image needs the audited runtime and test dependencies already installed. Commands supplied in a request, by a model or by a repository file cannot register a profile.

The broker streams complete Git objects in chunks of up to 1 MiB and 160 files into the isolated, network-disabled workspace, overlays the candidate and preserves tracked executable bits. The OCI job supports up to 4,096 files and 16 MiB. A trusted driver inside the container creates disposable Git metadata, checks the staged tree ID, then runs the tests with compact output. The `relay-integration` deadline is 300 seconds, and the other two commands allow 120 seconds. The host grades the exit status, final unittest summary, skipped cases and exact count. These are project-suite results. Independent held-out behavioral grading remains a separate gate. The original source history, remotes, secrets, external services and executable host mounts are unavailable to jobs. A project requiring those facilities needs a different reviewed profile.

With a registered profile, repository conversations run both their focused language verification and the complete-tree check before offering adoption. Without a registered profile, the restricted verifier still stages the full tree for supported layouts. It accepts eligible independent Python leaf modules and passive data outside the selection. Unsupported code, tests or configurations outside the profile stop verification. Operator-approved supplemental tests can exercise the focused route. The registered complete-tree profile freezes its expected count and test inputs.

A publication request uses the adopted candidate ID and both review revisions. The broker checks the current managed source, dependency revision and contiguous approved history back to the original pin, then derives the cumulative Git tree from exact blob identities. A missing proof, a changed verifier profile, an intervening unreviewed edit or a rollback invalidates the corresponding export. The separate GitHub integration owns remote permissions. [GitHub delivery](INTEGRATIONS.md)
