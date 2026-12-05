"""Read-only installed-model check; this never calls inference or pulls weights."""
import asyncio
import json

import httpx


async def model_status(settings, transport=None):
    provider, model = settings.provider, settings.local_model
    if provider != "local":
        return {"status": "simulated" if provider == "mock" else "not_local"}
    if settings.fallback or any(value != "local" for value in settings.routes.values()):
        return {"status": "invalid_routing", "name": model}
    try:
        async with asyncio.timeout(3), httpx.AsyncClient(
            trust_env=False, follow_redirects=False, timeout=2, transport=transport
        ) as client:
            async with client.stream("GET", settings.local_url + "/models",
                                     headers={"Accept-Encoding": "identity"}) as response:
                response.raise_for_status()
                data = bytearray()
                if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                    raise ValueError("Model catalog must be uncompressed")
                async for part in response.aiter_raw(chunk_size=8192):
                    data.extend(part)
                    if len(data) > 256_000:
                        raise ValueError("Model catalog exceeds bound")
            rows = json.loads(data)["data"]
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                raise ValueError("Invalid model catalog")
    except (TimeoutError, httpx.HTTPError, ValueError, KeyError, TypeError, RecursionError):
        return {"status": "unreachable", "name": model}
    aliases = {model, model.removesuffix(":latest") if model.endswith(":latest") else model + ":latest"}
    return {"status": "listed" if any(row.get("id") in aliases for row in rows
                                      if isinstance(row.get("id"), str)) else "missing", "name": model}


async def shared_status(peer, role):
    """Keep membership details in the existing admin-only Shared Relay panel."""
    if peer is None:
        return "not_configured"
    if role != "admin":
        return "see_admin"
    from starlette.concurrency import run_in_threadpool
    from relay_cluster.peer import PeerError
    try:
        state = await run_in_threadpool(peer.state)
    except (PeerError, OSError, ValueError):
        return "not_connected"
    return "connected" if state["status"] == "connected" else "not_connected"
