# Project skills and recurring intelligence

## Phase 12 acceptance criteria

The clean Cloud baseline matched upstream main at `55851f3c9df0b1b94eb185963ab26c68832e5f31`. All 450 existing offline tests passed. Codex authors and evaluates the platform. Relay executes its application-owned operations. Fixtures control remote responses.

| Capability | Observable acceptance gate |
|---|---|
| Skill lifecycle | Create an immutable typed revision, validate and test it, enable the exact reviewed version, discover and execute it on project data, then disable or roll back. Reject stale edits and calls that request unsupported tools or permissions. |
| Selection, provenance and reuse | Match English and Hebrew requirements, inspect the actual project-scoped result, and derive a disabled workflow from a recorded successful run. Reject absent, foreign and stale evidence. Keep private inputs and results out of the derived definition. |
| Persistent intelligence | Retrieve source, documents and reviewed decisions by scoped project and revision. Grade independent English-to-Hebrew and Hebrew-to-English queries at recall@3 of at least 75%, with unrelated-query abstention and zero cross-project disclosure. Report baseline and candidate outcomes. |
| Reviewed integrations | Exercise pinned repository reads and reviewed writes with a fake GitHub transport. Reject denied, stale and repeated writes and preserve ambiguous outcomes across restarts. Distinguish protocol tests from deployments and live accounts. |
| Recurring work | Turn the four named recurring intents into project-specific proposals. Exercise exact scopes, disabled skills, limited resources and recovery. Duplicate delivery or restart must not replay an external mutation. |
| Management UI | Use actual Cloud Chromium against a disposable Relay server to inspect a skill and complete its reviewed lifecycle. Test operator restrictions and project boundaries. |

Live account acceptance requires separate authorization, an approved test endpoint and appropriate scoped credentials. Keep independent grading inputs outside skill definitions, model context and runtime images.

## Create and use a skill

Open **Skills** and choose a project. A project skill is visible only within that project. An enabled global skill is discoverable in every project and reads data from the invoking project. Relay's single-operator roles apply across projects. The host grants the same four local capabilities to reviewed skills regardless of their scope.

1. As administrator, create a draft. Give it a title, description, operator instructions and English or Hebrew trigger phrases. Describe its inputs, steps and expected results. The instructions are text for the reviewer. The ordered, typed steps define what executes.
2. Inspect the version and digest, validate the definition and run its examples. Relay executes the steps on a disposable project named `skill-fixture` and checks the named output fields. Every step needs a test assertion. A version with failing cases cannot be enabled.
3. Review the declared capabilities and enable that version. Creating a later draft preserves the currently enabled revision. Edits and lifecycle operations use a generation check. To roll back, choose a previously enabled revision. New drafts retain released regression cases.
4. As operator, discover an enabled skill, supply its typed inputs, and run it. **Conversations → Skill** also matches a natural-language request against the reviewed triggers and title. It runs a unique match with no required inputs or one text input drawn from the request. Select a skill and supply its fields in **Skills** when selection is ambiguous or additional typed inputs are needed.
5. An administrator can derive a project-local draft from a completed execution receipt while the source revision and generation still match. The new draft has its own review lifecycle. Its provenance points to the original immutable definition and receipt. Scope, runtime input values and output text do not become new grants or defaults.

This example returns the current project's title and recent task states. In a disposable test project, the expected identifier is fixed.

```json
{
  "schema_version": 1,
  "title": "Project brief",
  "description": "Read the current project and its recent tasks.",
  "instructions": "Check the project identifier before using the brief.",
  "triggers": ["project brief", "סיכום פרויקט"],
  "inputs": {},
  "steps": [{"action": "project.summary", "arguments": {}}],
  "tests": [{"inputs": {}, "expect": [{"step": 0, "field": "project", "equals": "skill-fixture"}]}]
}
```

### Execution contract

| Step | Required host permission | Behavior |
|---|---|---|
| `project.summary` | `project.read` | Return the invoking project's ID, title and up to eight recent task IDs and states. |
| `project.memory_search` | `memory.context.read` | Search eligible project memory locally. Set `query`, optionally `limit` from 1 to 5 and `include_excerpts`. Results carry source IDs and revisions. |
| `project.source_status` | `source.index.read` | Inspect the recorded repository index revision and dirty flag. A refresh is a separate operator action. |
| `text.normalize` | `text.transform` | Normalize whitespace in bounded text and optionally apply Unicode case folding. |

A step argument can be a typed literal, an input reference such as `{"input":"query"}`, or an earlier step's typed field such as `{"step":0,"field":"title"}`. The grammar allows at most six steps and eight test cases. Each execution has a three-second limit and a 24 KiB transcript ceiling. Each scope holds at most 64 skills and each identity 32 versions. The host registry owns the tools, their argument types and the independent grant set. Adding an executable capability requires a host code change, permission review and denial tests. Skills cannot execute commands, install packages, invoke integrations or delegate permissions.

### HTTP API and review

Enumerate `GET /api/projects/{project}/skills` for the installed catalog and limits. `GET /discover?q=…` under that path returns ranked active versions. Fetch `/{scope}/{slug}?version=N` for an exact definition, history and status. An operator runs an active version with `POST /{scope}/{slug}/run` and `{"version":1,"inputs":{}}`. `GET /receipts` returns bounded, project-scoped metadata. Store at most 256 successful execution receipts per project. The registry commits the execution receipt, actor and audit link together. For conversations it also saves the result checkpoint and completion event in that transaction. Resuming a completed step returns the saved output after a process restart. Local skills execute deterministically with zero model calls.

Administrator routes accept a generation and act on a reviewed identity. `POST /{scope}/{slug}/draft` takes `definition` and `expected_generation` (zero for a new identity). Use `/{validate,test,enable,disable,rollback}` after the identity with `version` and `expected_generation`. `POST /derive` takes a `receipt_id`, a new `slug` and `expected_generation: 0`. The server supplies the project, actor and permission set. It rejects stale versions and rechecks derivation provenance inside the database transaction.

### Generalize one successful project step

An administrator can turn a literal text argument in an executed skill into a required text input. In **Skills → Create a draft from a receipt**, select the successful receipt and expand **Turn a constant into a required input**. Choose the one-based step number, its text argument name and a new trigger. Check the existing catalog before choosing a new identity. For example, a workflow which normalized one dispatch label can become a reusable label normalizer. A request for an arbitrary new tool needs a separate host change.

The API accepts an optional `parameterize` object on the existing `POST /derive` request. The API uses **zero-based** steps. For the first step, the object could be `{"step":0,"argument":"text","trigger":"normalize dispatch labels"}`. The source must still have the reviewed version, digest and generation recorded in the receipt. The operation preserves its actions, grants and example assertions, substitutes the original authored literal in each example's inputs, and records the source receipt, transformation and creator revision in the draft's provenance. Examples come from the reviewed definition. The execution receipt contributes no runtime input or output text.

Review the new behavior and test a fresh input before enabling the exact draft. In the dispatch example, submitting `{"text":"  NEW    LABEL 42  "}` to a whitespace-normalizing workflow with lowercase enabled must return `{"text":"new label 42"}`. The normal review, activation, disabling and rollback controls apply. Omitting `parameterize` keeps the original exact-copy operation.

### Reuse a completed workflow

A successful multi-step scheduled task can supply a draft for a new recurring workflow. Open its run history, choose reuse and select a new title and trigger. The administrator endpoint is `POST /api/projects/{project}/automations/runs/{run_id}/reuse`. It requires successful receipts for every step, checks the original scope against the current registry and returns the source run ID, plan digest and a draft. The original budget and expiry carry forward. The draft contains reviewed step arguments. Runtime results, credentials, activation approvals and webhook secrets stay out of it. Review and approve the new definition to activate it.

The scheduler supports scoped issue observations, managed-source deltas, test-failure proposals, topic research and exact enabled skill versions. Its external reads require their own project integration, reviewed destination and zero-cost confirmation. External writes continue through the integration approval ledger. [Recurring workflow guide](AUTOMATIONS.md) · [Provider approvals and retry behavior](INTEGRATIONS.md) · [Project memory and source references](KNOWLEDGE.md)

## Storage and recovery

SQLite schema v7 adds skill definitions, immutable versions, execution receipts and integration action keys. First startup checks the old schema and applies the new tables in a transaction. Back up the v6 database before upgrading. To reopen a previous release, restore the pre-upgrade copy into a fresh location. The normal v7 archive includes the new tables. Keep project data, archives and the separate credential vault private. [Recovery instructions](../BACKUP_AND_RECOVERY.md) · [Cloud verification commands](../TESTING.md)
