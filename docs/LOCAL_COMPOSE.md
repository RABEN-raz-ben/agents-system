# Relay on a local machine with Docker Compose

Use this path for the local workbench (and optionally the existing Shared Relay).
The host-installed service is documented separately in [Server setup](../SERVER_SETUP.md).

## One-time setup

Use Docker Compose v2, Git, and Python 3.12 on macOS/Linux or on WSL2 on Windows.
From the checkout run `./scripts/setup` once, then choose **one** profile:

| Profile | One-time configuration | Runtime |
| --- | --- | --- |
| CPU | `.venv/bin/python -m scripts.compose_setup cpu --model YOUR_INSTALLED_MODEL` | App and Ollama CPU |
| NVIDIA GPU | `.venv/bin/python -m scripts.compose_setup gpu --model YOUR_INSTALLED_MODEL` | App and Ollama GPU |
| Mac with native Ollama | `.venv/bin/python -m scripts.compose_setup mac --model YOUR_INSTALLED_MODEL` | App joins your existing Ollama through Docker Desktop; it does not start or stop Ollama |
| vLLM | Set `VLLM_MODEL_DIR` in the private `.env` to the path of an existing snapshot, then run `.venv/bin/python -m scripts.compose_setup vllm --model YOUR_SERVED_NAME` | App and vLLM with the mounted snapshot |
| Demo only | `.venv/bin/python -m scripts.compose_setup mock` | App with simulated answers, never a test of model quality |

On Mac, check `ollama list` on the host first. As Docker Desktop networking varies by
version, verify the Docker-to-host connection in **Workspace**. If the host-only
listener is inaccessible, use the native `./scripts/start` path instead. Do not
publish Ollama to the LAN to make this work. For managed Ollama, provisioning
an approved model into the Compose weights volume is an explicit operation;
startup never pulls model weights. See [server setup](../SERVER_SETUP.md) for
model preparation and hardware prerequisites. The app image and model service
images are not model weights.

The selected profile and model persist in the checkout's ignored private `.env`.
Use the same directory and existing Compose project name to retain the current
state and weights volumes. Do not run the native and Compose workbenches on the same port;
native SQLite state is separate. If changing profiles, run `docker compose down`
before saving the new profile. Clear old shell exports for the profile, model,
and Compose project name; Docker gives them precedence over `.env`.

## Start and stop

From the same checkout, including from a new terminal:

```sh
docker compose up -d
docker compose down
```

Use the commands separately; the second stops the first. Open
[the local workbench](http://127.0.0.1:8780/) and use the existing
`OPERATOR_TOKEN` from the private `.env` for normal work. For setup changes
and sharing enrollment use `ADMIN_TOKEN` privately. Do not print or share
the configuration. Never add the volume-deletion flag to `down`.

`docker compose ps` reports process health, not model readiness. In **Workspace**,
the selected model has its own status: listed, missing, unavailable, or simulated.
Listed means the catalog lists it; it does not prove a successful inference.
An unavailable selection is not replaced by a demo or cloud model. To check
real local inference explicitly:
`docker compose exec -T app python -m scripts.check_server --inference`.
Isolated execution and local learning/Worker do not start in this container;
those require the separate [native broker](ENGINEERING.md) and
[Worker or learning installation](DISTRIBUTED_RELAY.md#add-a-computer).
Compose does not mount a broker socket or a Docker socket.

## Shared Relay

Add `--shared-url EXISTING_HTTPS_ORIGIN --cluster-id EXISTING_CLUSTER_ID`
to the one-time profile command, then enroll through **Shared Relay** using a
scoped invitation. Both the existing role keys and the paired identity survive
restarts; the latter is stored in the local state volume. This is a companion
client; it does not execute shared Worker jobs itself. For those, enroll a
separately authorized [native Worker](VERCEL_CONTROL_PLANE.md#שימוש-יומיומי-עם-worker-עצמאי).
The Shared Relay panel reports pairing and connectivity, including when offline.
It never routes a failed shared operation to local SQLite. Local work remains
separate. Only the existing Coordinator holds its PostgreSQL DSN; no database
service is started or stopped here apart from the local workbench's in-process
SQLite state.

### Acceptance to run before promoting the draft

- Isolated fresh and upgrade runs: verify role keys and a seeded synthetic project
  across `down` / `up` from a fresh shell, reject a wrong key, verify the
  selected and missing model states and one authentic inference.
- On native Mac verify a model listed through Docker Desktop; `down` must leave
  it running. With a managed profile, verify the app and managed model stop.
- Run two separate clients against a disposable Coordinator + PostgreSQL with
  distinct scoped identities. Verify a shared fixture survives client restart,
  a private project is denied, and offline shared activity does not write locally.
  Do not use the live Coordinator/Render for these writes.
