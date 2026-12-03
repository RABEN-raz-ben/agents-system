# Install, move and operate Relay

Commands below run from the release checkout. Record its Git commit and keep a private copy of the matching configuration. A native installation and a Compose installation can exchange the same archive.

Use the dedicated [Vercel Coordinator and Render guide](docs/VERCEL_CONTROL_PLANE.md) for the central RABEN site.

## Physical Ubuntu deployment

For a new dedicated host, follow the [day-one Ubuntu installer](SERVER_SETUP.md). It installs the systemd service from a reviewed root-owned checkout. The native development launcher below is still useful on a workstation. Use the [migration and rollback sequence](MIGRATION_GUIDE.md), [backup and restore commands](BACKUP_AND_RECOVERY.md), and [disaster recovery checklist](DISASTER_RECOVERY.md) when transferring production state.

The managed profiles are mock, cpu, gpu and vllm. Keep one active per installation. From the host, authenticated readiness reports the database read check and current running/queued counts. To check actual inference, the operator can submit a synthetic task that requires local model-call events. This prints the resulting summary for separate quality review. Commands run from /opt/relay.

```sh
sudo /opt/relay-admin-venv/bin/python -B -m scripts.check_server
# On a running local-only profile with installed weights:
sudo /opt/relay-admin-venv/bin/python -B -m scripts.check_server --inference
```

Set TASK_ACTIVE and TASK_QUEUED in the private configuration to bound admission. A saturated queue rejects submissions with HTTP 429. If the scheduler cannot persist a terminal state, readiness and new submissions return HTTP 503. Check logs and storage, then restart to mark unfinished tasks as interrupted. Compose health uses authenticated scheduler readiness. `/healthz` remains a process-liveness probe. Also set per-model concurrency, context and residency within measured RAM/VRAM. The execution deadline starts when the scheduler admits a queued job to a running slot. Keep the single scheduler per data volume. [Model staging and switching](MODEL_COMPATIBILITY.md) · [Load, telemetry and quality](BENCHMARK_GUIDE.md)

Clean Ubuntu Server 24.04.5 on ARM64 passed the installer, local-only HTTP checks and a complete VM power cycle with persisted task verification. Physical power restoration, NVIDIA drivers, Tailscale device policy and the selected production model still need acceptance on the purchased machine. [Evidence](STATUS.md)

## Choose an installation

| Mode | Installation and application lifecycle | Persistent state and model |
| --- | --- | --- |
| Native private development, Ubuntu or macOS | From a reviewed checkout with CPython 3.12, run `./scripts/setup`, then `./scripts/start`. Stop with Ctrl-C. The launcher binds `127.0.0.1:8780` and runs one worker. | Keep the private `.env` and its `DATA_DIR` (default `.data`). Start with Mock. An optional installed loopback model has its own lifecycle. macOS is a documented option. Phase 14 validation ran in Linux Codex Cloud. |
| Managed private Ubuntu 24.04 host | From the reviewed root-owned release at `/opt/relay`, run `./scripts/server-install --dry-run --profile mock`. An authorized administrator applies the reviewed plan and operates the systemd unit. | `COMPOSE_PROJECT_NAME` selects the state and Ollama weights volumes. The app binds the host loopback port. Select one of `mock`, Ollama `cpu` or `gpu`, or `vllm`. |

For repeatable native setup without an index, stage the exact locked wheels for the operating system, architecture and CPython version in an owner-managed directory. Include the pip wheel from `infrastructure/pip-bootstrap.txt`. Both lock files enable pip hash checking. In a new checkout run the following with the absolute path to the wheel directory.

```sh
PIP_NO_INDEX=1 PIP_FIND_LINKS="$wheelhouse" ./scripts/setup
.venv/bin/python -m pip check
```

Use a dedicated unprivileged account and independent state for a native execution broker. The standard Compose systemd unit starts the app and its selected model service. Managed application editing, sandbox execution, lab workers and deliveries each require their documented private runtime and storage. See the commissioning matrix for the conditions under which those capabilities can be enabled. [Host topology](docs/SERVER_ACCEPTANCE.md) · [Execution setup](docs/ENGINEERING.md)

## Operate a managed host

Run from `/opt/relay`. The first command checks the rendered profile and the running containers for the configured project. It reports the configured console port, allowlisted health states, additional running containers and unexpected published ports. It exits unsuccessfully for an absent, unhealthy or mismatched deployment. Authenticated readiness checks access to the database and the work queues. [Server installation](SERVER_SETUP.md)

```sh
sudo /usr/bin/python3 -B -m scripts.server_host status
sudo systemctl status relay-workbench.service --no-pager
sudo /opt/relay-admin-venv/bin/python -B -m scripts.check_server --port 8780
```

- **Start and stop.** Use `sudo systemctl start relay-workbench.service` for the installed release. To stop, pause automation dispatch, drain or cancel accepted work, then use `sudo systemctl stop relay-workbench.service`. The service retains containers and volumes and starts again from already prepared images. Run readiness again after startup. A custom `RELAY_PORT` applies to host probes and tunnels. The container uses port 8780 internally.
- **Scheduling.** A fresh installation starts with global automation dispatch off. Ordinary upgrades retain the prior reviewed database setting. A successful restore requests a persistent global pause on its first startup. Set `RELAY_AUTOMATIONS_DISABLED=1` on any rehearsal target as a hard hold. Review the schedules, uncertain runs, integrations and sole active installation before an administrator explicitly re-enables dispatch. [Automation controls](docs/AUTOMATIONS.md)
- **Private access.** Keep model ports internal. Use the console directly on loopback, a restricted SSH forward, or Tailscale Serve with reviewed grants. An allowed device must still authenticate to Relay. Verify denial from a second unauthorized device. [Access and reboot checks](docs/SERVER_ACCEPTANCE.md#restore-reboot-and-private-access)
- **Diagnostics.** For an unhealthy or missing app, check `sudo journalctl -u relay-workbench -b -n 80`, free storage, then authenticated readiness. For an unhealthy runtime, check the selected service, staged inventory and resource limits. On NVIDIA use `nvidia-smi -L` and sample device use during an authorized local test. Inspect logs privately. Compose's full rendered configuration contains the role keys. An operator-authorized external inference request uses the separate terminal review and spend limit. [Model diagnostics](MODEL_COMPATIBILITY.md) · [Owner operations](#optional-owner-operations)
- **Upgrade and rollback.** Record the running Git SHA, app image ID, profile, project, configuration and task/file fingerprints before the change. Stop the service, verify an independent snapshot, and test the reviewed release with a fresh project or native data path and dispatch held. Preserve the old release, image, project volumes and private configuration. For rollback, stop the candidate, preserve its new writes for reconciliation, reopen the matched old release and storage, then compare the original fingerprints. [Cutover steps](MIGRATION_GUIDE.md#upgrades-and-rollback) · [Backup and recovery](BACKUP_AND_RECOVERY.md)

For a native app plus broker, stop both processes and use the combined recovery bundle to preserve installed application schemas, records and repository workspaces in the same recovery point. Back up credentials separately. Restore into a fresh generation and point the app at its `data` and the broker at its `broker` directory. [Combined recovery procedure](BACKUP_AND_RECOVERY.md)

Qualify the physical server before accepting sustained operation. Record the target's software versions, loopback and second-device access results, real-model identity, GPU placement and peak resources, non-mock workload score and p95 against owner-selected limits, time to readiness after reboot, and the restored task/file fingerprints from independent media. The Cloud install and Mock checks establish their measured scopes. Physical Ubuntu/NVIDIA commissioning, macOS on the current revision and live external credentials need their own observations. [Qualification steps](docs/SERVER_ACCEPTANCE.md)

## First boot

On Ubuntu Server 24.04 LTS install Python 3.12 with its venv module. For containers, install Docker Engine and its Compose plugin from Docker's Ubuntu repository. Give Docker administration to the deployment owner. Disk encryption and an encrypted backup destination protect the local SQLite database, workspace and role keys. [Ubuntu installation](https://ubuntu.com/server/docs/how-to/installation/) · [Docker Engine on Ubuntu](https://docs.docker.com/engine/install/ubuntu/) · [Moby engine license](https://github.com/moby/moby/blob/master/LICENSE)

```sh
./scripts/setup
.venv/bin/python -m unittest discover -s tests -q
```

Pip verifies the release's SHA-256 hashes when downloading distributions. To refresh a dependency, review its release and advisories, replace its pinned version and hashes from PyPI, then test a clean installation. Setup creates independent random role tokens in the owner's mode-0600 `.env`. Retrieve the appropriate token from that file locally. Keep one running service for each data directory. The default Mock needs only the app.

| Deployment | Start | Stop | State |
| --- | --- | --- | --- |
| Native | `./scripts/start` | Ctrl-C in its terminal | `DATA_DIR` from `.env`, initially `.data` |
| Compose | `docker compose up --build -d --wait app` | `docker compose stop app` | Project's `state` volume mounted at `/data` |

The image pins the Python base by digest. A fresh build selects current signed Bookworm candidates for PAM, libzstd and zlib, then verifies the previously reviewed minimum versions. Run `docker compose build --no-cache app` to refresh the package layer and record the resulting image ID and installed versions for acceptance. Keep the old image for byte-for-byte rollback. Application reachability and optional inference image assessment remain open. [PAM update](https://security-tracker.debian.org/tracker/DLA-4941-1) · [libzstd update](https://security-tracker.debian.org/tracker/DLA-4946-1) · [zlib update](https://security-tracker.debian.org/tracker/DLA-4951-1) · [Debian tracker](https://security-tracker.debian.org/tracker/)

Open `http://127.0.0.1:8780`. Check `curl --fail http://127.0.0.1:8780/healthz`, sign in with the operator key, then submit a synthetic task. Use automatic assignment for a generic task, or run the smoke script which explicitly selects Research and Software Engineer to exercise the QA delegate. Check the completed result and execution log. Restart and reopen the saved task.

The Compose app runs as UID/GID 10001 with a read-only root, writable `/data`, bounded tmpfs, CPU/memory/process limits and dropped capabilities. A host loopback port uses the console bridge. Ollama lives exclusively on a second, internal network. Only the app joins both networks. The console bridge can carry outbound traffic, so the application also enforces destination and approval checks. Running with `RELAY_PORT` changes the published Compose port; adjust health checks and the private proxy accordingly. The host recipe CLI uses the standard 8780 port.

## Enable integrations for a project

The application exposes only administrator-installed project profiles. Deploy with no profiles for local-only operation. On managed egress networks, allow only the public origins used by the reviewed profiles and the DNS and TLS infrastructure they require. The optional host broker handles public website snapshot replay. Keep the broker socket private and preserve the existing networkless execution limits. [Integration setup](docs/INTEGRATIONS.md) · [Credential backup](BACKUP_AND_RECOVERY.md)

## Provision local weights

Set `MODEL_PROVIDER=local` and `MODEL_LOCAL_NAME=qwen2.5:7b` in the private configuration. Native runs use `MODEL_LOCAL_URL=http://127.0.0.1:11434/v1`; start a loopback Ollama service with `OLLAMA_NO_CLOUD=1`. For vLLM, point the local URL at its loopback OpenAI-compatible server and select a model with a chat template. An operator must provision the exact model before the first task. Ollama's runtime uses MIT, and vLLM uses Apache-2.0. Check the specific weights' license and disk requirements when selecting a tag. [Ollama local-only mode](https://docs.ollama.com/faq) · [Ollama license](https://github.com/ollama/ollama/blob/main/LICENSE) · [vLLM serving](https://docs.vllm.ai/en/stable/serving/online_serving/) · [vLLM license](https://github.com/vllm-project/vllm/blob/main/LICENSE) · [Qwen 7B model](https://ollama.com/library/qwen2.5:7b) · [Qwen 7B license](https://huggingface.co/Qwen/Qwen2.5-7B-Instruct/blob/main/LICENSE)

The two Ollama Compose profiles share a `weights` volume at `/root/.ollama` and the private service alias `ollama`. vLLM mounts a separate staged snapshot. Activate one profile at a time. Stop any previously running model service before provisioning. The following examples use the default project. Supply the same `-p` project name throughout when running a migrated instance.

Each inference container defaults to a quota of four CPUs, 8 GiB of system RAM and 256 processes/threads. To size the service for a larger model or context, set `OLLAMA_CPU_LIMIT`, `OLLAMA_MEMORY_LIMIT` and `OLLAMA_PIDS_LIMIT` in the deployment's private `.env`, then recreate the selected service. Reserve RAM and CPU time for the app and OS, including the Docker Desktop VM when applicable. The GPU profile requests one NVIDIA device. Its VRAM capacity and model placement are separate from the container's system RAM limit. Use `ollama ps`, `docker stats` and, on NVIDIA hosts, `nvidia-smi` during a representative task to verify the allocation.

Check free storage on both the host and Docker's VM disk before pulling the runtime image. During the arm64 Docker Desktop rehearsal, the Ollama image layers totaled 2.35 GiB compressed. The host started with about 40 GiB free and had only 279 MiB free at one observation. After removal of the test image and volumes it had about 39 GiB free. The six required files for the existing 4.7 GB model were individually mounted read-only from the host. Allow for image extraction, Docker VM growth, weights and other active workloads on your own installation.

The same rehearsal completed one HTTP task on Qwen2.5 7B using Ollama 0.40.19 with the default inference quotas. The QA worker and manager made two local calls totaling 542 provider-reported tokens in 24.21 seconds of client wall time. Ollama reported 100% CPU execution and a context of 4,096. An in-flight sample measured 4.748 GiB and 25 PIDs. The CPU task used the model's private network and an unexposed inference port.

**Offline transfer.** From a trusted Ollama installation with a complete, idle model store, pack only its `models` directory. Use a private staging path with enough capacity; the example copies all installed models. Check the received archive's SHA-256 against the source over an authenticated channel. On a fresh target volume, import as below. This transfer excludes the source Ollama signing key.

```sh
umask 077
mkdir -p "$HOME/relay-transfer"
# On the source host; substitute its actual Ollama models parent if different.
tar -C "$HOME/.ollama" -cf "$HOME/relay-transfer/weights.tar" models
# On the target, after verifying provenance and checksum.
docker compose --profile cpu run --rm --no-deps -T --entrypoint sh ollama-cpu -ec '
  cd /root/.ollama
  test ! -e models
  tar --no-same-owner --keep-old-files -xpf -
  test -d models/manifests && test -d models/blobs
' < "$HOME/relay-transfer/weights.tar"
```

**Operator-approved registry download.** To populate only one model from its official registry, use a temporary downloader with the standard Docker bridge and only the weights volume. It serves on its own loopback and receives no project data or application keys. The regular model container keeps its internal network. This operation contacts the registry and requires disk capacity and network access. Use the published release resolving to your platform and record the resulting image and model IDs. [Ollama Docker installation](https://docs.ollama.com/docker) · [Pinned Ollama release](https://github.com/ollama/ollama/releases/tag/v0.40.19)

```sh
project=relay-workbench
loader="relay-weight-loader-$$"
docker compose -p "$project" --profile cpu create ollama-cpu
docker volume inspect "${project}_weights" --format '{{.Name}}'
docker run -d --name "$loader" --network bridge \
  -e OLLAMA_NO_CLOUD=1 -e OLLAMA_HOST=127.0.0.1:11434 \
  -v "${project}_weights:/root/.ollama" \
  ollama/ollama:0.40.19@sha256:7e8c7ba387b11b09dcce1eff1118b1ab433564ed263434a7730c209f2ee346f4
docker exec "$loader" ollama pull qwen2.5:7b
docker exec "$loader" ollama list
docker stop "$loader"
docker rm "$loader"
```

Start and inspect the CPU deployment with `docker compose --profile cpu up --build -d --wait app ollama-cpu`, then `docker compose exec ollama-cpu ollama list`. For an NVIDIA server, first install the compatible host driver and the NVIDIA Container Toolkit, configure its Docker runtime, and verify `nvidia-smi`. Stop `ollama-cpu` if active, then use `docker compose --profile gpu up --build -d --wait app ollama-gpu`. Check `docker compose exec ollama-gpu ollama ps` during inference for actual execution placement, then run the benchmark in TESTING.md. Add `--require-exact` when the acceptance criterion is an exact answer on every local fixture. A successful API health check covers the app process; use a completed task's `model.call` events to confirm the intended model did real inference. [NVIDIA setup](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html) · [Compose GPU reservations](https://docs.docker.com/compose/how-tos/gpu-support/)

## Back up a stopped installation

Choose a fresh snapshot path on private storage outside the source tree. Wait for jobs and interactive owner CLI requests to finish or cancel them. Stop the app and keep the installation idle until the snapshot finishes. Archives contain task history, notes, recipes, approval/audit data and project workspace files. Configuration, access keys, extra agent-profile files and model weights travel separately. Preserve them using a private encrypted channel or generate new access keys at the destination. SHA-256 and SQLite integrity checks detect corruption. Authenticate the transfer separately, for example with SSH using a verified host key.

**Native source.** Adjust the first path to the configured data directory.

```sh
umask 077
.venv/bin/python -m scripts.archive backup .data "$HOME/relay-transfer/relay-snapshot"
.venv/bin/python -m scripts.archive verify "$HOME/relay-transfer/relay-snapshot"
```

**Compose source.** Export using the installed release image. An anonymous volume at `/home/relay` inherits the image directory's UID 10001 ownership; it provides temporary disk capacity independently of the small `/tmp` tmpfs. Docker copies the finished snapshot to the host with the local operator's ownership. Run the final cleanup only after successful verification. It removes the stopped export helper and its anonymous scratch volume. The named `state` volume persists. [Docker volume initialization](https://docs.docker.com/engine/storage/volumes/)

```sh
set -e
umask 077
project=relay-workbench
holder="relay-snapshot-export-$$"
snapshot="$HOME/relay-transfer/relay-snapshot"
test ! -e "$snapshot"
test ! -L "$snapshot"
mkdir -p "$(dirname "$snapshot")"
docker compose -p "$project" stop app
docker compose -p "$project" run --no-deps -T --name "$holder" -v /home/relay \
  app python -m scripts.archive backup /data /home/relay/snapshot
docker cp "$holder:/home/relay/snapshot" "$snapshot"
.venv/bin/python -m scripts.archive verify "$snapshot"
docker rm -v "$holder"
```

## Restore and cut over

Transfer the snapshot to the same release on the new server. Run `./scripts/setup` there, restore the chosen model/routing settings locally, and verify the archive. A restored task that had been running when its service stopped is marked interrupted during recovery.

**Native destination.** The destination directory must be absent. After restoration set `DATA_DIR` in `.env` to its absolute path, then start normally.

```sh
.venv/bin/python -m scripts.archive restore "$HOME/relay-transfer/relay-snapshot" "$HOME/relay-restored"
RELAY_AUTOMATIONS_DISABLED=1 DATA_DIR="$HOME/relay-restored" ./scripts/start
```

**Compose destination.** Start with a fresh Compose project and keep its app stopped during import. Choose a unique project name below. Retain that name in `COMPOSE_PROJECT_NAME` in `.env`, or supply its `-p` flag on every subsequent Compose command. This selects the destination project's state and weights volumes. Complete local smoke tests and keep the old instance stopped while both would use port 8780.

```sh
set -e
umask 077
target=relay-cutover
snapshot="$HOME/relay-transfer/relay-snapshot"
docker compose -p "$target" build app
.venv/bin/python -m scripts.compose_state import --project "$target" "$snapshot"
RELAY_AUTOMATIONS_DISABLED=1 docker compose -p "$target" up -d --no-build --pull never --wait app
curl --fail http://127.0.0.1:8780/healthz
```

Build the target app from the release you intend to run. The importer runs in that image as the service UID. It locks the target volume, verifies the staged copy and leaves an interruption marker if publication fails. App startup refuses a marked volume. Preserve it for diagnosis and retry into a new, empty project. Keep workflows held until one authorized copy is selected and an administrator reviews missed and uncertain runs. On rollback, stop the destination and start the original release with its original configuration and data. Retain the verified archive until the new deployment has passed history, document, recipe, cancellation and model checks. [Target acceptance steps](docs/SERVER_ACCEPTANCE.md)

A Docker Desktop rehearsal exported and restored a completed task and a workspace file between two independent named volumes. The receiving app reopened the saved result and contents as UID/GID 10001, with mode 0700 on the state directory and 0600 on the database and file. A second import into the populated destination was refused. Physical Ubuntu, CUDA, model-volume provisioning and tailnet connectivity require checks on the target host.

## Optional owner operations

For an owner-approved handoff of a completed local task, run the host CLI below with its 32-character task ID. The CLI retrieves only from loopback, shows the external destination, exact outbound messages and budget, and requires a fresh one-time confirmation. The first line of the manager result and the newly entered owner instruction form the payload. Full history, worker reports, task ID and the workspace role key stay out of that payload. Receipts are kept in the private native owner ledger. This flow was verified with synthetic transports.

```sh
cd /opt/relay
sudo /opt/relay-admin-venv/bin/python -B -m scripts.external --local-task TASK_ID --max-usd 0.01 --max-output-tokens 256
```

For one external inference request, set the endpoint, model name, key and both positive USD-per-million-token prices in the host's private environment. The native owner terminal shows the exact payload and recipient for a one-time confirmation. The CLI records its decision in the host's `DATA_DIR` database. For Compose-only hosts, set a separate private native owner data directory for this CLI. To archive a standalone owner ledger which has never had a workspace, finish all owner requests and run `.venv/bin/python -m scripts.archive backup OWNER_DATA_DIR NEW_ARCHIVE_DIR --allow-missing-workspace`. The same verify and restore commands apply. External keys are omitted from the Compose app environment. A dispatch that loses its receipt still consumes its reserved local allowance.

```sh
.venv/bin/python -m scripts.external --max-usd 0.01 --max-output-tokens 256
```

Saved recipes have an optional local command for crontab. Use the command displayed in Automations from the checkout's directory. Each invocation submits one new task and prints its ID. Role keys remain in the private environment. The host operator maintains scheduling, run frequency and any desired deduplication.

For remote access, authenticate the server and owner device into the desired tailnet. Limit TCP 443 on this server to authorized identities/devices in its access policy, enable HTTPS certificates, and inspect existing Serve listeners before choosing a free port. Enable **Serve** for tailnet access. Keep public Funnel disabled. The web console still requires its role token.

```sh
tailscale serve status
tailscale serve --bg --https=443 http://127.0.0.1:8780
tailscale serve status
```

Open the HTTPS node URL from an approved device and verify sign-in. Check that an unapproved device cannot reach it. To remove this listener, use `tailscale serve --bg --https=443 http://127.0.0.1:8780 off`. Keep system switches, Docker administration and the model endpoint private. Tailscale's open-source client has a BSD-style license, and use of its hosted coordination service has separate terms. [Tailscale Serve](https://tailscale.com/docs/reference/tailscale-cli/serve) · [Access grants](https://tailscale.com/docs/features/access-control/grants) · [Tailscale client license](https://github.com/tailscale/tailscale/blob/main/LICENSE)
