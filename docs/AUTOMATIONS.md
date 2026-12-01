# Scheduled workflows

Select a project and open **Scheduled workflows**. This dashboard covers work run by the Relay service in the background. **Automations** still opens the saved recipes for manual runs.

[Hebrew dashboard with completed test workflows](scheduled-workflows-he.png)

## Build and review a schedule

1. Enter an instruction and select an IANA time zone such as `Asia/Jerusalem`. **Interpret schedule** suggests a trigger and steps. **Set up manually** opens the same editor.
2. Choose a workflow template or review **Steps and permissions**. Each step has a named action, exact arguments, and an optional condition that compares one top-level field from an earlier completed receipt with a JSON value.
3. Set the deadline, retry limit and token allowance under **Run budgets**. Relay enforces zero external model spend. Choose the missed-run policy and an optional expiration with a UTC offset.
4. Select **Review exact workflow** and check the rendered schedule and scope. The administrator selects **Activate reviewed workflow** to save and enable that definition. A changed definition needs a fresh review. Pause the earlier workflow before replacing it.

| Trigger | Example |
|---|---|
| One time | `Tomorrow at 09:00, summarize this project` |
| Fixed interval | `Every 30 minutes, inspect Relay host health` |
| Daily calendar | `Every morning, summarize this project` |
| Weekly calendar | `Every Monday at 09:00, review open GitHub issues and suggest priorities` |
| Monthly calendar | `Every month on the 1st at 08:00, summarize this project` |
| Signed event | `When event service.failed, investigate available logs` |

Hebrew scheduling phrases are also supported. For example, `כל בוקר בשעה 08:00, סכם את הפרויקט`. Use explicit times for precise review. An interval follows an elapsed UTC cadence anchored to its first planned slot. Calendar triggers follow the saved time zone. Missing local times are skipped, repeated times use their first occurrence, and monthly dates that do not exist in that month are skipped.

## Recurring project reviews

Each schedule belongs to the selected project. An administrator reviews the rendered trigger, exact arguments and grants before activation. A natural-language draft leaves ambiguous integration choices empty. Fill the required fields and confirm that the exact read is nonbillable. Unsupported tasks can be configured manually from the available actions.

| Instruction | What the receipt measures |
|---|---|
| `Every morning review changes in this project` | `project.changes` compares file names and SHA-256 digests from the project’s managed workspace. The first observation saves a baseline. Later receipts show counts and up to ten added, modified and removed paths per category. The complete manifest must fit a 10,000-byte checkpoint. Changing the broker binding requires a fresh review. |
| `Daily check new issues from the approved repository` | `github.new_issues` calls the pinned GitHub integration’s fixed open-issues GET. The first scan saves the highest visible issue number. Later scans report visible open issues with higher numbers, including links and titles. GitHub supplies at most ten records per scan, and the adapter filters pull requests. A closed issue or one outside that window may never be observed. |
| `Every Monday inspect test failures and propose fixes` | `project.test_failures` inspects the latest repository verification in each of the project’s 32 most recent repository runs with checkpoints. Up to twelve proposals include the receipt ID, counts, diagnostic, source revision and matching locations when available. A newer passing check clears the prior failure for that run. An operator decides whether to change any code. |
| `Weekly research database indexing using https://docs.example.com/indexing` | `research.topic` reads one exact public HTTPS URL from an enabled, credential-free web integration and extracts a passage relevant to the reviewed topic. The receipt includes retrieval time, content hash and source URL. A missing term match is recorded explicitly. The host must be approved, and the source URL must be free of query parameters. Each approved topic/source pair is a separate step. |
| `Daily run project skill brief v1` | `skill.run` requires an enabled, validated and tested version. Review pins its scope, version, digest, generation, capabilities and exact inputs. Each run checks that grant again. The schedule retains the skill receipt ID and action names. Disabling and enabling the skill invalidates the earlier schedule grant. |

Issue and research receipts apply to the approved integration revision and credential epoch. Changing either, disabling the profile or retargeting the repository requires administrator review. An interruption after dispatching a remote read or recording a skill execution leaves an uncertain outcome and pauses the schedule. Completed earlier steps keep their checkpoints. Local file comparison and verification inspection can resume within the attempt budget. If retained history no longer contains a previous observation, the next successful comparison explicitly establishes a baseline.

Templates include project activity, local host health, the configured model catalog, and managed source status. A host health template samples the local Relay process. A remote service health or log step uses the exact approved capability of an enabled infrastructure integration. Add a GitHub integration to review its designated repository. A request to resume an earlier run needs the exact conversation and resumable run IDs. The scheduled step is pinned to the reviewed plan and cannot start an unrelated run.

Use `integration.read` for an exact unattended read on an approved HTTP, GitHub or infrastructure integration. Set `confirm_no_cost: true` in the step arguments only after checking the upstream operation is nonbillable. The grant includes the project, operation, arguments, destination and integration revision. Scope changes require fresh review. Use `integration.review` to create a pending one-use request. Approve it in **Integrations** after reviewing the destination and arguments. The scheduled step records the approval request and leaves the external operation for the administrator.

## Manage runs and alerts

Open a workflow to inspect its next due time, latest outcome and approved definition. An operator can run an enabled workflow immediately, pause it, cancel its active run, and read or acknowledge notifications. An administrator can resume a paused workflow after the current scope is checked. Pause blocks future dispatch for that workflow. Inspect the active run if an action was already dispatched. Use its **Cancel run** control to request cancellation.

New databases and upgrades from a release without scheduling start with global dispatch off. An administrator enables the global switch after reviewing the definitions and target host. Each workflow also needs its own reviewed activation. An ordinary restart retains the existing switch and approved definitions. The global switch stops new dispatch and requests cancellation of active work across all projects.

Earlier releases initialized the switch to on. At startup Relay checks the latest recorded switch decision. In a database that has never recorded a switch decision, Relay preserves the old enabled setting only when the audit records an administrator creating or resuming a current plan in the same project. Otherwise Relay pauses dispatch and retains the definitions for administrator review.

Native and Compose imports place the restored copy on hold before its first scheduler tick. Startup cancels queued occurrences and retains uncertain dispatches for inspection. Review completed, cancelled, and uncertain work, pause any unwanted definitions, and stop the old scheduler before enabling the new copy. The host can enforce the hold with `RELAY_AUTOMATIONS_DISABLED=1`. After changing that setting to `0` and restarting, the administrator must still enable the global switch. The independent laboratory worker needs its own approved profiles and outbox. [Restore procedures](../BACKUP_AND_RECOVERY.md)

**Skip missed runs** records an overdue occurrence as skipped when it is more than 30 seconds late. **Latest eligible slot** can run the most recent eligible occurrence after a restart. Multiple missed slots coalesce and each workflow has at most one queued or running occurrence. An event or timer that overlaps an active occurrence can be recorded as skipped. Run deadlines and schedule expiration still apply.

Open **Run history** for step attempts, checkpoints, receipts and error codes. Relay resumes safe interrupted work from its stored checkpoints and uses bounded retries for eligible inputs. When the outcome of a dispatched operation is uncertain, Relay pauses its schedule. Check the destination and existing receipts before deciding whether to resume. Notifications stay in Relay and remain available after the browser closes. A project can retain up to 32 definitions. Each definition retains up to 200 terminal runs, with uncertain outcomes prioritized. Recurring intervals are at least 30 seconds. Each run supports up to eight steps, a maximum four-minute deadline, and a local token budget. The configured model catalog shows what is already available to Relay. Remote release discovery requires a separately reviewed integration action.

## Send an approved event

Create an event workflow and select **Issue webhook key** from its administrator controls. Copy the returned path and key. Issuing a replacement invalidates the previous key. The key belongs to one workflow and should remain with the approved sender.

Version 1 signs the exact request bytes using HMAC-SHA256. Sign the UTF-8 prefix `v1\n{project}\n{schedule_id}\n{unix_seconds}\n{delivery_id}\n` followed by the raw JSON body. Send `Content-Type: application/json`, `X-Relay-Timestamp`, `X-Relay-Delivery`, and `X-Relay-Signature: sha256=<hex>`. The body carries the exact event name and an optional summary of up to 1024 bytes. Relay rejects signatures beyond a five-minute time window and deduplicates delivery IDs within the retained history. The bounded delivery ledger fails closed before evicting a key whose signature could still be valid.

The following example sends a local test event to an existing approved schedule. Paste the path and key when prompted. Replace `service.failed` with the event name reviewed for that schedule.

```python
from getpass import getpass
import hashlib
import hmac
import json
from time import time
from urllib.request import Request, urlopen
from uuid import uuid4

relay_path = input("Webhook path: ").strip()
if not relay_path.startswith("/webhooks/automations/"):
    raise ValueError("Use the path issued by the local Relay instance")
_, _, _, project, schedule_id = relay_path.split("/")
secret = getpass("Webhook signing key: ").encode("ascii")
timestamp = str(int(time()))
delivery = uuid4().hex
body = json.dumps({"event": "service.failed", "summary": "Local monitoring test."}).encode()
prefix = f"v1\n{project}\n{schedule_id}\n{timestamp}\n{delivery}\n".encode("ascii")
digest = hmac.new(secret, prefix + body, hashlib.sha256).hexdigest()
request = Request("http://127.0.0.1:8780" + relay_path, body, {
    "Content-Type": "application/json",
    "X-Relay-Timestamp": timestamp,
    "X-Relay-Delivery": delivery,
    "X-Relay-Signature": "sha256=" + digest,
})
with urlopen(request, timeout=5) as response:
    print(response.read().decode())
```

A reviewed lab profile can send a maintenance intent to a separately configured worker. The lab owns candidate evaluation and release review. [Lab schedules](LAB.md)

Relay stores workflow definitions, run checkpoints and notifications in SQLite. Keep webhook credentials with the installation's protected credential backups, outside standard data archives. Reissue a key after restoring when its original file is unavailable. [Backup and recovery](../BACKUP_AND_RECOVERY.md)

## Schedule a controlled improvement study

In **Scheduled workflows**, enter “Every Sunday at 09:15, analyze recent task failures, test candidate improvements and prepare a review.” The Hebrew phrase “שיפור מבוקר” also selects the controlled experiment. Review the time zone, local calendar time, project, outbox and step arguments. An administrator activates the exact reviewed definition. Existing `improvement` workflows keep their original retrieval experiment and OCI requirements.

The `controlled-improvement` profile starts with these reviewed defaults.

```json
{
  "profile": "controlled-improvement",
  "limits": {"max_candidates": 2, "wall_seconds": 60, "cpu_seconds": 20, "max_cost_usd": 0},
  "research_sources": []
}
```

The scheduler accepts one or two candidates, 1–120 wall seconds, 1–60 CPU seconds and zero external spend. The separate worker applies the lower of its operator-set ceiling and each approved limit. The CPU limit covers the isolated comparison process. The wall limit also covers any reviewed research. An operator can run the following command on an owner-only Cloud lab home and outbox to consume one eligible occurrence.

```sh
.venv/bin/python -m lab --home "$lab_home" worker --once --outbox "$outbox" \
  --profile controlled-improvement --max-candidates 1 --cpu-seconds 8 --wall-seconds 45
```

The project administrator can inspect the input window using authenticated `GET /api/projects/{project}/automations/lab-outcomes`. At dispatch Relay snapshots up to eight recent terminal outcomes. Rows carry opaque references, source, status, recorded provenance, allowlisted diagnostic codes and an optional verification digest. The queue omits task text, model output, credentials, source code and project file paths. Duplicate delivery uses the original run ID. The lab ledger retains a claimed or interrupted request for inspection and refuses automatic redispatch.

Research defaults to an empty source list. Add at most two source IDs to the step and grant each intended source separately to the lab worker with `--allow-source`. The intersection determines which fixed public metadata endpoints the worker can read. The model catalog covers two embedding publishers. The tool catalog includes `github-ruff-project` for Ruff's GitHub project metadata and `github-ruff-release` for its latest stable release metadata. `github-relay-dependencies` provides bounded defensive advisory metadata. Use `python -m lab --home "$lab_home" sources` to inspect every destination offline. Project identity, timestamps, source hashes, reported licenses and selected binary sizes can inform a review. Resource consumption, local compatibility and benchmark improvements still require separate measurements. [Lab operator guide](LAB.md)
