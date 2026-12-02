# Transfer to the first physical server

Run the source and target privately. Assign a unique Compose project, snapshot directory and acceptance port for each trial. Record the release SHA, active model names/digests, profile, role mappings and the operator who owns the cutover. Keep the source available for rollback. One data directory supports one scheduler.

SQLite schema v14 adds the independent Mwmbl search permission. Existing projects start with this scope disabled. An administrator can enable it independently in Project integrations. Restore a pre-upgrade archive to roll back to v13.

SQLite schema v13 adds a separate link-following permission for automatic public research. Existing search grants keep their prior scope on upgrade. Administrators can enable or revoke link following under Project integrations. To return to v12, restore a verified pre-upgrade archive.

SQLite schema v12 records the scope of automatic search consent. Existing grants retain their DuckDuckGo, Open-Meteo and ESPN permissions. Administrators can enable official product pages and Wikipedia discovery under Project integrations. Returning to v11 requires a verified pre-upgrade archive.

SQLite schema v11 adds a per-project administrator grant for automatic public searches. Fresh and upgraded projects start with per-request review. Returning to v10 requires a verified pre-upgrade archive.

SQLite schema v10 expands the conversation depth choices to five and preserves saved selections. To return to v9, restore a verified pre-v10 archive.

SQLite schema v9 adds a nullable execution strength to conversation runs. The selection survives interruption and restart. Earlier runs retain their original planning limits. To return to a v8 build, restore a verified pre-upgrade archive.

Replies to selected passages use SQLite schema v8. Startup adds a nullable column for the ordered quotes and comments in one transaction. Existing messages keep their original text. For rollback to v7, restore a verified pre-upgrade archive.

Phase 12 upgrades the workbench to SQLite v7 when the candidate starts. Verify a pre-upgrade archive, start the candidate on a fresh restored copy with automations held, and confirm project records, skill revisions and integration action receipts before an authorized cutover. Use the pre-upgrade archive with the previous release for rollback.

Phase 6 keeps production data at SQLite v6 and creates a separate lab ledger. The lab can rehearse a release with verified archives and fresh destinations. Review a candidate, its independent evaluation and any required index migration before opening staged service. [Lab release rehearsal](docs/LAB.md)

## 1. Move the reviewed code

If a trusted private remote is configured, clone it and check out the reviewed commit in /opt/relay. This checkout has no configured remote. The following alternative uses the existing repository history and works with encrypted removable media or an authenticated private SSH transfer.

```sh
# Source, using a new filename on an already-mounted private destination
umask 077
branch=codex/private-ai-foundation
media=/mnt/relay-transfer
test -d "$media" && test ! -e "$media/relay.bundle" &&
  git bundle create "$media/relay.bundle" "$branch"
git bundle verify "$media/relay.bundle"
git rev-parse "$branch"
```

On the Ubuntu machine compare the expected commit through a trusted channel. The bundle contains Git history. It excludes ignored local settings, private data and weights.

```sh
sudo git clone -b codex/private-ai-foundation /mnt/relay-transfer/relay.bundle /opt/relay
sudo git -C /opt/relay rev-parse HEAD
cd /opt/relay
./scripts/server-install --dry-run --profile mock
sudo ./scripts/server-install --apply --profile mock
```

## 2. Copy and verify state

Record a completed source task's ID and original result digest. For Mock, the installed smoke prints both. Also record a known workspace file and an expected knowledge record. Drain active jobs and pause owner-managed scheduled recipes on the source. Take and verify a stopped snapshot. Record SHA-256 of its manifest independently. Transfer the complete directory on encrypted media or over SSH to an authenticated host. Verify the manifest against the independent digest and run archive verification again. The archive does not authenticate its own origin. [Backup commands](BACKUP_AND_RECOVERY.md)

## 3. Restore and select a project

Use a root shell on the Ubuntu host. Install and smoke-test the empty Mock deployment first. Stop its unit before changing the configured project. Choose a fresh identifier, for example relay-cutover-01.

```sh
cd /opt/relay
set -eu
systemctl stop relay-workbench.service
target=relay-cutover-01
snapshot=/mnt/relay-transfer/first-snapshot
python3 -m scripts.archive verify "$snapshot"
docker compose -p "$target" build app
python3 -m scripts.compose_state import --project "$target" "$snapshot"
python3 -c 'from pathlib import Path; import sys; from scripts.config import update_env; update_env(Path(".env"), {"COMPOSE_PROJECT_NAME":sys.argv[1]})' "$target"
systemctl start relay-workbench.service
curl --fail http://127.0.0.1:8780/healthz
docker compose -p "$target" exec -T app python -m scripts.check_server
```

Use the candidate release to build the target image before import. If import fails after acquiring the volume lock and placing the interruption marker, keep that volume for diagnosis and retry from the verified snapshot into a new project. Check the source task digest, known file and knowledge record, then run a new synthetic task, cancel another, reboot once and reopen the saved result. Check owner access and Viewer rejection. Keep real writes paused until the checks pass. Stage the selected model in **this project** and run its inference check. Ollama weights use project-specific volumes. For a vLLM model use its trusted local directory. Transfer original role credentials only when retaining them is necessary. Newly generated keys suffice for restored data. Configure any extra profiles and scheduler entries privately. [Model management](MODEL_COMPATIBILITY.md) · [Startup and tailnet](SERVER_SETUP.md)

## Upgrades and rollback

1. In a maintenance window record the current commit, project, profile, bind mounts, model digests and app image ID. Back up the private config outside Git on encrypted storage with mode 0600. Store the release bundle or retain the old Git refs. Stop scheduled submissions and the unit before exporting a verified snapshot. Keep the old code, old project volumes and installed runtime images throughout acceptance.
2. Review changes to Compose, package versions, model licenses, schema and service unit. Import the approved commit into the same repo, require a clean tracked tree, then use `git switch --detach APPROVED_COMMIT`. Select a **new** project name in the private configuration while the unit is stopped. Build the candidate app. Use the snapshot's release to verify/export and the candidate to import. Phase 5 accepts exact v1 through v5 snapshots and adds schedules, run checkpoints and deduplication ledgers in SQLite v6 on first start. The archive also includes integration profiles, receipts, memory revisions, compactions and the derived local index. Set RELAY_AUTOMATIONS_DISABLED=1 on a restore rehearsal until the target is approved for cutover. Restore any needed credentials separately and review or reissue pending integration actions. Keep the original volume for rollback to the old release. Back up an enabled broker separately. Never open the sole production database with untested code.
3. Import into the candidate project as above. Stage matching weights for that project. Run the installer plan and apply for its profile. If a shipped systemd unit changed, compare it with the installed unit, preserve the old unit and explicitly install the reviewed replacement while stopped. Run synthetic acceptance, observe queue load, verify the historical digest, and test a return to the old release before enabling real traffic.
4. **Rollback before writes.** Stop the candidate unit while its config still selects the candidate project. Return the checkout to the recorded commit, restore its mode-0600 configuration (including its original project and profile) and original unit. If a host administration virtual environment changed, rebuild it from the old release lock or use the retained version. Run `systemctl daemon-reload` and `systemctl start relay-workbench.service`. The old project still owns its original data and image. Verify its digest and health. An OS kernel or driver change has an independent rollback path via the previous known-good kernel or host backup.
5. **Rollback after writes.** Stop the candidate and preserve a second verified snapshot before any switch. Record the new task IDs and changes and decide with the owner how to reconcile them. An old release serving its old data will omit subsequent writes. Retain both copies until reconciliation and acceptance finish.

From the new checkout run `.venv/bin/python -m scripts.rehearse_restore --run --from-revision b42d8a9` to rehearse an upgrade from the audited release. It builds the source from the reviewed local Git object and the candidate from this checkout, creates synthetic data, transfers it and returns to the original image and volume. Previous development rehearsals used v1 on both ends. See the status ledger for Phase 1 evidence before upgrading the target host. [Failure procedures](DISASTER_RECOVERY.md) · [Current status](STATUS.md)
