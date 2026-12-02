# State backup and recovery

The unit of recovery is a consistent SQLite database **and** its project workspace. A snapshot includes jobs, conversation messages, plans and checkpoints, events, knowledge, recipes, approvals and the audit trail. Credentials, the model inventory, custom role definitions, inference weights and OS configuration need separate protected copies. Backups contain plaintext prompts and files. Mount an encrypted, owner-only destination and keep a second, offline copy. Verify the actual mount before writing so a disconnected backup disk cannot silently fill the root filesystem.

An installation with an execution broker also owns project source trees, Git history, dependency caches and managed applications with persistent SQLite rows. Use the combined cold recovery procedure below. A raw copy taken with an older release requires the same absolute broker root for linked Git worktrees. Save delivered ZIPs independently of expiring previews. [Broker setup and boundaries](docs/ENGINEERING.md)

Integration profiles and receipts travel with SQLite v4. Credential files are stored under `DATA_DIR/integration-credentials` and excluded from the regular archive. Keep an independently encrypted backup of the owner-only directory if you need to recover the same tokens. Preserve directory mode 0700, file mode 0600 and the service account's ownership. Alternatively provision new credentials after restore. The integration's stored credential reference can remain visible with its vault file absent. An action that requires the missing credential is blocked. Relay invalidates pending integration approvals at startup and marks claimed actions interrupted. Inspect the remote state before re-approving writes.

SQLite v5 archives contain project memories, versions, source digests, compaction extracts and their derived search indexes. Treat vectors as derived private data and encrypt archives along with their workspace. The archive verification checks the exact database schema and integrity. Restore the matching execution broker data separately to resume source-dependent work and reconfigure the same loopback embedding service if needed. If the installed embedding digest changes, Relay recomputes vectors as it retrieves. A v5 archive is for a v5-capable release. Use the pre-upgrade backup to roll back to an older release.

SQLite v7 adds reviewed skill revisions, local execution receipts and integration action keys to the workbench archive. Restore those tables with their original project and action history so an interrupted external write retains its recorded status. Preserve a v6 archive before upgrading if rollback to the older application is required.

SQLite v6 archives include automation definitions, paused state, run checkpoints, notices and delivery history. Store webhook signing files separately under `DATA_DIR/automation-webhooks` or issue replacement keys after restore. Use `RELAY_AUTOMATIONS_DISABLED=1` on a rehearsal target and keep the original scheduler stopped when activating the restored copy. Replace the source's schedule state only after reviewing uncertain runs and deciding how to handle catch-up on the target.

The evaluator owns a separate lab ledger, protected reports and review stage. Use the evaluator procedure below with separate custody. Keep the old outbox offline for reconciliation. Pin a reviewed release bundle to its digests and keep a verified incumbent state archive for rollback. [Lab guide](docs/LAB.md)

## Combined cold recovery with a native broker

The combined service and evaluator archive commands require Linux with a readable `/proc/self/mountinfo` to check filesystem boundaries. On macOS, use the existing workbench-only `scripts.archive` for the Relay database and legacy workspace. Run the combined recovery drill on an authorized Linux host.

Use the matching reviewed Relay release and its virtual environment. Drain work, stop each managed application through its approved stop action and stop both the API and broker. Stop old broker versions manually because only releases with the recovery fence participate in its lock. After a crash, use the original broker to reconcile surviving workers and stop them before retrying. The helper takes both service locks, refuses live application registrations, and rejects unfinished repository adoption journals. Reconcile adoption through the original broker. Keep an isolated old generation for rollback.

Use disjoint owner-only native service roots and an existing trusted destination parent on encrypted storage. Run as the OS account that already owns both native directories. Preserve separate service identities and vault access controls on installations with different owners. Stage stopped volume data through its own owner's export before combining it. Each output name must be new. The bundle contains private application rows, prompts, source, grants and audit history. Keep the manifest fingerprint independently, under the same custody as the backup.

```sh
umask 077
.venv/bin/python -m scripts.system_archive backup --data "$DATA_DIR" --broker "$BROKER_ROOT" --output "$snapshot"
# Set digest to manifest_sha256 from the trusted backup receipt.
.venv/bin/python -m scripts.system_archive verify "$snapshot" --manifest-sha256 "$digest"
.venv/bin/python -m scripts.system_archive restore "$snapshot" "$fresh_generation" --manifest-sha256 "$digest"
```

The fresh generation contains `data/` and `broker/`. The first API startup applies the persistent scheduler hold. All managed applications start stopped. The helper copies installed databases and event history, rebuilds the runtime catalog without sessions or pending candidates, and drops pending repository verification grants. Committed repository history, managed worktree files, dependency grants and cached blobs travel with the broker. The restore validates the exact recorded Git reference files and relocates them to the fresh generation. Choose its final path **before** restore. Moving it afterwards invalidates absolute references. Linux mount inventory must show no nested mounts in the copied trees. An independently mounted credential vault excluded from the Relay snapshot can remain in place. Bind mounts, archived links and special files are refused. Completed adoption history is preserved.

Role keys, provider and webhook secret files, independently protected evaluator inputs, host settings, model weights, OCI images and expiring delivery URLs require separate custody or reprovisioning. Project and application data can contain secrets users entered themselves. Authenticate with rotated service keys, compare stored records and source digests, then explicitly start a selected private application to generate a new preview and role passwords. Test both a restored row and denial for its old credentials. Leave automation paused until the original host is fenced and an administrator reconciles uncertain work.

For a stopped Compose API with a native broker, keep **both** services stopped throughout capture. Export the stopped source project using `scripts.compose_state export --project "$source_project" "$cold_volume_snapshot"` and `scripts.archive restore "$cold_volume_snapshot" "$fresh_native_staging"`. Use that private staging directory as `--data` above. To rehearse a combined bundle on a fresh Compose target, verify the system fingerprint, restore the combined generation to its final path, and import `"$snapshot/relay"` with the existing Compose importer. Configure the native broker with the restored `broker/`. Rehearse with a held scheduler and a reviewed, already installed image. The native system drill and the Compose volume drill measure their respective paths separately.

## Evaluator-owner cold recovery

The evaluator owner stops the worker, pauses handoff producers and preserves its input outbox offline. Use a **separate owner-only encrypted location** for the protected bundle. The general service snapshot and CI should never receive it. Resolve abandoned candidate worktrees against the approved source repository first. The helper rejects nonempty experimental worktrees and unknown lab-home contents.

```sh
umask 077
.venv/bin/python -m scripts.lab_archive backup "$LAB_HOME" "$protected_bundle"
.venv/bin/python -m scripts.lab_archive verify "$protected_bundle" --manifest-sha256 "$evaluator_digest"
.venv/bin/python -m scripts.lab_archive restore "$protected_bundle" "$fresh_private_generation" --manifest-sha256 "$evaluator_digest"
```

The new `lab/` keeps the evaluator SQLite ledger and private reports. Queued and running requests are marked interrupted before publication. Previously running experiments are marked interrupted. The previous configuration stage, if present, is retained under the sibling `quarantined-configuration-stage/` for owner review. The original snapshot preserves historical queue and stage state. Use a fresh empty outbox, reconcile delivered IDs, protected datasets, approved source commits, models and signed artifacts separately, and authorize any new request explicitly. A copied stage does not authorize a release. External holdouts and prior raw evidence stay under the evaluator's independent custody.

Run the disposable, unprivileged Linux drill to verify the normal service and evaluator paths. It creates only synthetic data and generates a sanitized receipt. Its elapsed times describe this fixture and host.

```sh
.venv/bin/python -m scripts.accept_system_restore --output output/system-restore.json
```

## Take a snapshot

Finish or cancel active work and wait for terminal status. Finish interactive provider requests. Stop the application for the whole copy. The helper refuses live apps and occupied output paths. Run from the installed checkout with access to its Docker daemon. On a root-owned installation use a trusted administrator shell. Set the actual project name and mounted backup directory first.

```sh
set -eu
umask 077
project=relay-workbench
mountpoint -q /mnt/relay-backup
snapshot=/mnt/relay-backup/relay-$(date -u +%Y%m%dT%H%M%SZ)
sudo systemctl stop relay-workbench.service
python3 -m scripts.compose_state export --project "$project" "$snapshot"
python3 -m scripts.archive verify "$snapshot"
sudo systemctl start relay-workbench.service
```

For a Compose deployment managed directly, use `docker compose -p "$project" stop app` and restart the same selected services afterward. On native installs stop the launcher, then run `python3 -m scripts.archive backup .data "$snapshot"`. Backup checks the archive and synchronizes out to the containing directory. If a storage error appears after a destination already exists, preserve it and verify it from an independent copy before treating it as a recovery point. Explicitly restore availability of the original service after addressing the failure. Export creates a temporary container and scratch volume. If the host loses power during export, review the temporary container named relay-export-* before cleaning it.

Record the release commit, archive manifest SHA-256, timestamp and recovery point on a separate trusted medium. Keep `.env` (0600), model settings/identities, relevant systemd configuration and disk recovery keys separately encrypted. Restoring a snapshot also restores pending approvals, so inspect them after migration and request fresh approval for any moved file.

## Verify on independent storage

```sh
target=relay-restore-test
python3 -m scripts.archive verify "$snapshot"
docker compose -p "$target" build app
python3 -m scripts.compose_state import --project "$target" "$snapshot"
RELAY_AUTOMATIONS_DISABLED=1 RELAY_PORT=18780 MODEL_PROVIDER=mock MODEL_ROUTES='{}' MODEL_FALLBACK='' \
  docker compose -p "$target" up -d --no-build --pull never --wait app
docker compose -p "$target" exec -T app python -m scripts.smoke
docker compose -p "$target" stop app
```

Choose a fresh project on each rehearsal and build its app from the target release. The importer verifies the snapshot twice and shares the app's exclusive volume lock. A failed publication leaves an interruption marker that blocks app startup. Preserve that volume for diagnosis and retry with a fresh project. Budget disk for the snapshot, verified staging tree, temporary tar and destination. Set TMPDIR to a private directory on encrypted storage with sufficient space. Check a *pre-backup* task ID and its original SHA-256 with `scripts.smoke --port 18780 --verify-task ID --result-sha256 DIGEST`. Also compare a saved conversation, workspace file, knowledge record, schedule and integration settings to known originals. The host hold writes the global automation pause to SQLite. Removing the environment setting allows an administrator to re-enable workflows explicitly after reviewing run state.

For an isolated native rehearsal, use the full trusted commit ID of Relay's schema-v5 release and a fresh output path. The harness creates only disposable data. It validates authenticated historical records, separately copied nonsecret host settings, runtime hold, credential and webhook exclusions, role key rotation, migration to v6 and a fresh rollback under the previous release. Text generation uses deterministic Mock.

```sh
.venv/bin/python -m scripts.accept_restore --output output/restore-drill \
  --from-revision b2edecf079ebaea69496ccbb5760e1b3ec5a63d6
```

Take a backup before every upgrade and at an owner-chosen interval. A daily successful copy implies up to roughly 24 hours of lost writes, plus any missed runs. Track the last **verified** copy. Measure elapsed restore and acceptance time on target for an RTO. Rotate generations only after verifying a newer independent copy. No job automatically deletes older backups. To rehearse the Compose path and return to the source using a disposable task and workspace file, run `.venv/bin/python -m scripts.rehearse_restore --run`. Provide `--image "$reviewed_image_id"` with an exact already available `sha256:…` image ID to run the disposable rehearsal without builds or pulls. [Disaster procedures](DISASTER_RECOVERY.md) · [Target server acceptance](docs/SERVER_ACCEPTANCE.md)

### Restore a pinned repository

The combined archive includes each project's checkout index, active source projection and adopted verification history. Pending verification grants are cleared in the archived copy. The external catalog contains the Git objects and private, operator-owned check profiles. Capture the catalog independently during the same cold recovery window. Keep private grading profiles with the trusted operator and record the checksums of both backups in independent storage.

For each active pin, identify its project, source alias and exact commit from the checkout receipt. On the catalog host, retain a local reference to that commit and create a self-contained bundle. Use fresh destination paths and keep the mirror available for the duration of capture.

```sh
git --git-dir="$mirror" cat-file -e "$commit^{commit}"
git --git-dir="$mirror" update-ref "refs/relay-recovery/$commit" "$commit"
git --git-dir="$mirror" bundle create "$bundle" "refs/relay-recovery/$commit"
git --git-dir="$mirror" bundle verify "$bundle"
sha256sum "$bundle"
```

On the recovery host, verify the saved checksum, restore a fresh bare mirror under the same project and source alias, and restore the exact check profile from its independent backup. The Git catalog root may move. Configure its new path with `--repository-catalog`.

```sh
git init --bare "$new_mirror"
git --git-dir="$new_mirror" fetch "$bundle" "refs/relay-recovery/$commit:refs/relay-recovery/$commit"
git --git-dir="$new_mirror" cat-file -t "$commit"
```

Reissue `checkout.attach` with the same source alias and commit. It checks the retained commit and returns the existing pin. Read a known indexed blob and compare it with the saved ID. Project conversations can then resume from the restored active files. Obtain fresh verification for pending candidates. If a bundle is unavailable, the operator can repopulate the mirror from an authorized upstream containing the exact old commit. Upstream branch names may have moved and unreachable commits may have been collected. Without matching objects, keep the affected project on hold.
