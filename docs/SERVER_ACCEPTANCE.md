# Supervised server acceptance

Use one private Ubuntu Server 24.04 LTS host, one Relay app process per data directory, and one selected local inference service. The installer's explicit `--apply` enables and starts the core service for commissioning. Keep scheduled dispatch and routine traffic held while qualifying the intended hardware and data paths. Record the full release commit, image IDs, local model revision and quantization, date and topology beside every receipt. Carry forward the development-host results as a reference.

## Select the topology

| Topology | What to install | Checks |
|---|---|---|
| macOS native development | Python 3.12, the project's hashed dependencies, and optionally an installed loopback-only Ollama model. The native launcher is `scripts/start`. | Documented topology. Prior Darwin fixtures have their own recorded revisions. Phase 14 validation runs in Codex Cloud. |
| Ubuntu core service | Use the reviewed installer, systemd, and Compose. Start with `mock` for readiness, access control and recovery. The `cpu` profile uses an explicitly staged local model with no NVIDIA dependency. | Loopback-only app bind, no published inference endpoint, backup/restore, reboot, cancellation, manual role checks, and local inference before opening routine use. |
| Ubuntu NVIDIA service | Install a supported driver and Container Toolkit and use `gpu`. Consider `vllm` when the pinned runtime and exact local weights fit the measured requirements. | Host and container device visibility, model placement, inference and load at the planned context, stable memory, thermal headroom, and a CPU fallback rehearsal. |
| Full engineering on one private host | Run native Relay as a dedicated service account with the local broker socket configured. Use rootless Podman or rootless Docker on Linux. Select an already installed local model with JSON output. | Broker limits, both HTTP and broker health paths, terminal receipts, browser checks, delivery links and managed repository restore. The shipped systemd/Compose configuration boots the core service and omits the optional broker. |

For the full runtime, follow the same-host broker and native app setup. Give the broker only its private repository/artifact directory and the reviewed execution image. Keep the broker data, lab, and test state in separate owner-only directories. Never attach the engine socket to the app or to a job. A lab worker can consume only the explicitly configured outbox. The release procedure and outbox mount are separate from boot. [Broker setup](ENGINEERING.md) · [Rootless Docker](https://docs.docker.com/engine/security/rootless/) · [Host boundaries](../SECURITY.md) · [Lab operations](LAB.md)

For a fresh native development checkout, run `./scripts/setup` with Python 3.12 available, then `./scripts/start` and open `http://127.0.0.1:8780`. Setup provisions Python dependencies. Use the generated owner-only `.env` locally and validate both operator and viewer before enabling integrations. If an approved loopback model is unavailable, keep the default Mock for infrastructure checks and label its outputs simulated. Use a different state location from a running release.

## Inspect, qualify and measure

Run on the target, during a supervised window. Save output in a private directory. The example assumes /opt/relay and the default local port. The commands below do not install a model.

~~~sh
cd /opt/relay
umask 077
git rev-parse HEAD
uname -m
df -h / /var/lib/docker /opt/relay
sudo docker info --format 'engine={{.ServerVersion}} cgroup={{.CgroupVersion}} arch={{.Architecture}}'
sudo docker compose version
sudo /usr/bin/python3 -B -m scripts.server_host status
sudo docker compose --profile '*' ps
sudo docker compose port app 8780
curl --fail http://127.0.0.1:8780/healthz
sudo docker compose exec -T app python -m scripts.check_server
~~~

Check mounts and free space independently for images, weights, working files and the backup destination. Verify the provider has no published port, then try the application port from a second machine on the LAN. Inspect an authenticated readiness response and verify the same project or task fingerprint before and after reboot. Check native/Compose log access, broker free space and job deadlines. Capture an explicit denial from a viewer and approval/denial of a harmless synthetic action. [Docker port publishing](https://docs.docker.com/engine/network/port-publishing/) · [Recovery checks](../BACKUP_AND_RECOVERY.md)

For a full engineering host, check the chosen engine as the unprivileged broker user and inspect the actual cgroup v2 memory, swap, CPU quota and PID controls. Run the image-specific OCI gate and pressure tests on an approved, disposable target before allowing jobs. For a core-only host record which optional runtimes are absent. Keep any sample task content, logs, secrets and full Compose configuration in private storage. [Engineering acceptance commands](../TESTING.md) · [Operator status checks](../DEPLOYMENT.md#operate-a-managed-host)

On an NVIDIA deployment, run `nvidia-smi -L` on the host and use `sudo docker compose exec -T ollama-gpu nvidia-smi -L` or the equivalent vLLM service when the image has the utility. Check expected device visibility and placement during inference. An Ollama deployment can inspect live placement with `sudo docker compose exec -T ollama-gpu ollama ps`. For vLLM keep the service private, confirm the local model loads, and save engine logs and GPU samples while a client runs. [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/install-guide.html) · [Ollama GPU support](https://docs.ollama.com/gpu) · [vLLM benchmark metrics](https://docs.vllm.ai/en/stable/benchmarking/cli/)

After an already provisioned model passes local readiness, perform one warm-up and two comparable benchmark runs. The benchmark reads the selected Compose model identity and private endpoint from the app environment. The sample uses the real local provider and its synthetic public inputs.

~~~sh
sudo docker compose exec -T app python -m scripts.check_server --inference
sudo docker compose exec -T app python -m scripts.benchmark \
  --provider local --mode model --parallel 1,2 --repeat 3 > relay-direct.json
sudo docker compose exec -T app python -m scripts.benchmark \
  --provider local --mode tasks --parallel 1,2 --repeat 3 > relay-agent-workflow.json
~~~

For a native loopback model, run the same benchmark from the venv with its actual URL and model ID, using `--gpu` to sample a supported host. On a Compose target, sample `nvidia-smi` on the host and `docker stats` for the intended service while benchmarks run. Record GPU process, peak VRAM, peak RAM, CPU throttling, token counts, p50/p95, failures, timeouts, queue settings, test completion and exact answers. If approved for physical measurement, record GPU thermal and clock behavior during sustained utilization and use a power meter for whole-host consumption. A container's resource view can omit the host's real peak. The benchmark reports end-to-end latency. Record first-token latency separately if the selected serving engine measures it.

Set a latency and throughput acceptance threshold from the owner's workload before testing. Hold context, model revision, quantization, concurrency and test cases fixed when comparing profiles. Start with one resident model and one admitted task, measure again with two tasks, and raise limits only after checking queue behavior and memory headroom. Rehearse restoring the previously accepted routing and model settings. Switching between offline-compatible Ollama CPU and GPU profiles is an operator action after active work drains. [Model selection](../MODEL_COMPATIBILITY.md) · [Sizing and evidence](../HARDWARE_REQUIREMENTS.md)

## Restore, reboot and private access

- Run the [clean restore drill](../BACKUP_AND_RECOVERY.md#verify-on-independent-storage) against disposable data with automation held. Verify a historical task and file, project/conversation, knowledge record, schedule and integration profile from the snapshot. Back up owner settings and credential files independently. Compare known digests over authenticated HTTP.
- Reboot in an agreed window. Record the Linux boot ID before and after, whether the disk needed to be unlocked, time to authenticated readiness, and the verified historical task SHA-256. Verify one new job. Use a verified independent backup and a fresh target for the rollback drill.
- Keep Relay loopback-bound. Use a reviewed narrow SSH tunnel or Tailscale Serve with scoped grants to authorized devices. Verify receipt from an allowed device, failure from a denied device, and an app-level role check on the allowed device. Keep Funnel disabled. Broker preview URLs are short-lived and local to the broker host. [Private access steps](../SERVER_SETUP.md#גישה-פרטית-דרך-tailscale) · [Tailscale grants](https://tailscale.com/docs/features/access-control/grants/grants-explained)
- For recovery capture the age of the latest independent verified backup, elapsed restore time, reason for rollback, and any data newer than the recovery point. Hold schedules until review of pending, missed and uncertain executions is complete. [Disaster playbook](../DISASTER_RECOVERY.md)

For an already authorized SSH account on a private network, verify the server host key and run this foreground tunnel from the client. Open `http://127.0.0.1:18780` and sign in with its Relay role key. Close the tunnel when finished. Restrict the SSH server account to the required host and port forwarding policy. [OpenSSH client manual](https://man.openbsd.org/ssh)

~~~sh
ssh -a -NT -o ExitOnForwardFailure=yes -L 127.0.0.1:18780:127.0.0.1:8780 owner@relay-host
~~~

Phase 7 development evidence covers a Darwin ARM64 host and local Linux ARM64 OCI where recorded in the [acceptance matrix](PLATFORM_ACCEPTANCE.md). The physical Ubuntu/NVIDIA board, CUDA/vLLM model load, rootless target broker, physical restart and storage recovery, sustained GPU/power measurements, and second-device private access require target receipts.
