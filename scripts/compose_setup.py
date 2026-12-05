"""Persist the local Compose profile without replacing existing role keys."""
import argparse
from pathlib import Path

from scripts.config import ROOT, initialize, read_env, update_env
from scripts.server_profile import routing


def configure(root: Path, profile: str, model: str | None, shared_url=None, cluster_id=None):
    from models.settings import Settings
    from relay_cluster.peer import peer_config

    if profile == "mac":
        values = {"RELAY_PROFILE": "mac", "COMPOSE_MODEL_SERVICE": "docker-desktop",
                  "COMPOSE_MODEL_URL": "http://host.docker.internal:11434/v1", "MODEL_PROVIDER": "local"}
    else:
        values = routing(profile)
    values.update(COMPOSE_PROFILES=profile if profile in {"cpu", "gpu", "vllm"} else "",
                  RELAY_SHARED_URL=shared_url or "", RELAY_SHARED_CLUSTER_ID=cluster_id or "",
                  RELAY_COMPOSE_LOCAL_ONLY="0" if profile == "mock" else "1",
                  MODEL_ROUTES="{}", MODEL_FALLBACK="")
    initialize(root)
    path = root / ".env"
    current = read_env(path)
    if current.get("RELAY_SHARED_URL") and shared_url is None and cluster_id is None:
        values.update(RELAY_SHARED_URL=current["RELAY_SHARED_URL"],
                      RELAY_SHARED_CLUSTER_ID=current.get("RELAY_SHARED_CLUSTER_ID", ""))
    if model is not None:
        values["MODEL_LOCAL_NAME"] = model
    elif profile != "mock" and current.get("RELAY_PROFILE", "mock") != profile:
        raise ValueError("Specify the exact installed model with --model when changing model profiles")
    if profile != "mock":
        if not (values.get("MODEL_LOCAL_NAME") or current.get("MODEL_LOCAL_NAME")):
            raise ValueError("Specify an exact installed model with --model")
    effective = {**current, **values}
    Settings.from_env({**effective, "MODEL_LOCAL_URL": values["COMPOSE_MODEL_URL"],
                       "MODEL_LOCAL_SERVICE": values["COMPOSE_MODEL_SERVICE"]})
    if bool(values["RELAY_SHARED_URL"]) != bool(values["RELAY_SHARED_CLUSTER_ID"]):
        raise ValueError("Configure both the Coordinator HTTPS origin and the cluster ID")
    if values["RELAY_SHARED_URL"] and not values["RELAY_SHARED_URL"].startswith("https://"):
        raise ValueError("Shared Compose requires a Coordinator HTTPS origin")
    peer_config({**values, "RELAY_SHARED_WORKER": "0"})
    update_env(path, values)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=("mock", "cpu", "gpu", "vllm", "mac"))
    parser.add_argument("--model", help="Exact already-installed model name")
    parser.add_argument("--shared-url", help="Existing Coordinator HTTPS origin")
    parser.add_argument("--cluster-id", help="Pinned cluster identifier, not a secret")
    args = parser.parse_args()
    try:
        configure(ROOT, args.profile, args.model, args.shared_url, args.cluster_id)
    except (ValueError, OSError) as error:
        parser.exit(1, f"Compose setup stopped: {error}\n")
    print("Profile saved. Use docker compose up -d or docker compose down from this directory.")


if __name__ == "__main__":
    main()
