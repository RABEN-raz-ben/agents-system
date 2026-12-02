"""Produce a private example archive through Relay's in-process API and Mock model."""

import argparse
import asyncio
import json
import os
import secrets
import tempfile
from pathlib import Path

from .common import open_directory


PROJECT = "inspector-demo"
OTHER_PROJECT = "demo-other-project"
PROMPT_MARKER = "PRIVATE_SYNTHETIC_PROMPT_MARKER"
OTHER_MARKER = "PRIVATE_SECOND_PROJECT_MARKER"


async def _conversation(client, project, prompt):
    response = await client.post("/api/projects", json={"id": project, "title": project})
    response.raise_for_status()
    base = f"/api/projects/{project}/conversations"
    response = await client.post(base, json={"title": "דוגמה / Example"})
    response.raise_for_status()
    conversation_id = response.json()["id"]
    conversation = f"{base}/{conversation_id}"
    response = await client.post(conversation + "/messages", json={"prompt": prompt, "mode": "direct"})
    response.raise_for_status()
    run_id = response.json()["id"]
    run_path = f"{conversation}/runs/{run_id}"
    async with asyncio.timeout(15):
        while True:
            response = await client.get(run_path)
            response.raise_for_status()
            run = response.json()
            if run["status"] not in {"queued", "running"}:
                break
            await asyncio.sleep(0.02)
    if run["status"] != "completed" or run["result"].get("simulated") is not True:
        raise RuntimeError("Expected a completed Mock conversation in the private producer")
    response = await client.get(conversation)
    response.raise_for_status()
    if not any(msg["role"] == "user" and msg["content"] == prompt
               for msg in response.json()["messages"]):
        raise RuntimeError("The private producer did not persist the expected synthetic message")

    events = []
    after = 0
    while True:
        response = await client.get(run_path + "/events", params={"after": after, "limit": 3})
        response.raise_for_status()
        page = response.json()
        if not page:
            break
        for event in page:
            if event["id"] <= after:
                raise RuntimeError("The private producer returned a non-advancing event cursor")
            after = event["id"]
            events.append((after, event["kind"]))
        if len(events) > 1000:
            raise RuntimeError("The demo exceeded its event budget")
    return {
        "conversation_id": conversation_id,
        "run_id": run_id,
        "status": run["status"],
        "verification_status": run["result"]["verification"]["status"],
        "event_ids": [event_id for event_id, _ in events],
        "event_kinds": [kind for _, kind in events],
        "usage": run["usage"],
    }


async def _produce(data_dir):
    import httpx

    from backend.app import create_app

    # This is the fixture producer, in a new data directory. The Inspector never
    # starts Relay, reads role keys, or imports this producer.
    env = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
    env.update(DATA_DIR=str(data_dir), MODEL_PROVIDER="mock", RELAY_AUTOMATIONS_DISABLED="1")
    app = create_app(env)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://relay.invalid",
            headers={"Authorization": "Bearer " + env["OPERATOR_TOKEN"]},
            trust_env=False,
        ) as client:
            own = await _conversation(client, PROJECT, "סכם במשפט אחד את נושא הכותב. " + PROMPT_MARKER)
            other = await _conversation(client, OTHER_PROJECT, "Give a short greeting. " + OTHER_MARKER)
    return own, other


def generate_demo(destination: Path) -> dict:
    """Create destination/archive and return identifiers observed via Relay's API."""
    from scripts.archive import backup

    destination = Path(destination).absolute()
    if not destination.name or destination.name == "..":
        raise ValueError("Select a fresh output directory.")
    with open_directory(destination.parent) as parent:
        os.mkdir(destination.name, mode=0o700, dir_fd=parent)
    archive = destination / "archive"
    with tempfile.TemporaryDirectory(dir=destination, prefix="producer-") as data:
        own, other = asyncio.run(_produce(Path(data)))
        # The application and its instance lock have closed before the supported
        # backup routine acquires its own lock and validates the SQLite snapshot.
        backup(data, archive)
    return {
        "archive": str(archive.resolve()),
        "project": PROJECT,
        **own,
        "other_project": OTHER_PROJECT,
        "other_run_id": other["run_id"],
        "producer": "Relay ASGI / Mock",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="fresh private directory (must not exist)")
    args = parser.parse_args(argv)
    try:
        metadata = generate_demo(args.out)
    except FileExistsError:
        parser.exit(2, "The demo needs a fresh output directory.\n")
    except (OSError, ValueError):
        parser.exit(2, "Could not create the private demo at the supplied path.\n")
    print(json.dumps(metadata, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
