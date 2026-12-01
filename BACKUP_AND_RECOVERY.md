# State backup and recovery

The unit of recovery is a consistent SQLite database **and** its project workspace. A snapshot includes jobs, conversation messages, plans and checkpoints, events, knowledge, recipes, approvals and the audit trail. Credentials, the model inventory, custom role definitions, inference weights and OS configuration need separate protected copies. Backups contain plaintext prompts and files. Mount an encrypted, owner-only destination and keep a second, offline copy. Verify the actual mount before writing so a disconnected backup disk cannot silently fill the root filesystem.

The optional execution broker has its own private host data root. Shut down both services before backing up that root separately. Preserve the broker root's absolute path when restoring its managed Git worktrees, since Git's metadata contains absolute paths. Verify the project source and repository before enabling jobs after recovery. Save delivered ZIPs independently of expiring previews. [Broker setup and boundaries](docs/ENGINEERING.md)

Integration profiles and receipts travel with SQLite v4. Credential files are stored under `DATA_DIR/integration-credentials` and excluded from the regular archive. Keep an independently encrypted backup of the owner-only directory if you need to recover the same tokens. Preserve directory mode 0700, file mode 0600 and the service account's ownership. Alternatively provision new credentials after restore. The integration's stored credential reference can remain visible with its vault file absent. An action that requires the missing credential is blocked. Relay invalidates pending integration approvals at startup and marks claimed actions interrupted. Inspect the remote state before re-approving writes.

SQLite v5 archives contain project memories, versions, source digests, compaction extracts and their derived search indexes. Treat vectors as derived private data and encrypt archives along with their workspace. The archive verification checks the exact database schema and integrity. Restore the matching execution broker data separately to resume source-dependent work and reconfigure the same loopback embedding service if needed. If the installed embedding digest changes, Relay recomputes vectors as it retrieves. A v5 archive is for a v5-capable release. Use the pre-upgrade backup to roll back to an older release.

SQLite v7 adds reviewed skill revisions, local execution receipts and integration action keys to the workbench archive. Restore those tables with their original project and action history so an interrupted external write retains its recorded status. Preserve a v6 archive before upgrading if rollback to the older application is required.

SQLite v6 archives include automation definitions, paused state, run checkpoints, notices and delivery history. Store webhook signing files separately under `DATA_DIR/automation-webhooks` or issue replacement keys after restore. Use `RELAY_AUTOMATIONS_DISABLED=1` on a rehearsal target and keep the original scheduler stopped when activating the restored copy. Replace the source's schedule state only after reviewing uncertain runs and deciding how to handle catch-up on the target.

The lab ledger and report directories are separate from the Relay state archive. Stop the lab worker when copying its owner-only home. Preserve the outbox and its ledger together when moving the worker so consumed requests remain deduplicated. Pin a reviewed release bundle to its digests and keep a verified incumbent state archive for rollback. Use a fresh, held stage and verify any candidate-specific migration independently. [Lab guide](docs/LAB.md)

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
