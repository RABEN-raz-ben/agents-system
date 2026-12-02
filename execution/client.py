"""Async client for the opt-in local broker. Unavailable sockets fail closed."""

import asyncio
import json
from pathlib import Path

from .protocol import Envelope, ExecutionError, FRAME_LIMIT, VERSION, encode


class BrokerClient:
    def __init__(self, socket):
        path = Path(socket)
        if not path.is_absolute() or len(str(path).encode()) > 100:
            raise ValueError("Execution requires an absolute, short Unix socket path")
        self.socket = str(path)

    async def strategies(self, project="default"):
        """Discover supported engines without hanging the console on a busy or absent broker."""
        try:
            async with asyncio.timeout(2):
                probe = await self.call(project, "probe")
        except (ExecutionError, TimeoutError):
            return set()
        if probe == {"version": VERSION}:  # A pre-managed-app broker.
            return {"engineering", "repository"}
        supported = probe.get("strategies")
        if not isinstance(supported, list):
            return set()
        return {name for name in ("engineering", "repository", "application") if name in supported}

    async def call(self, project, operation, arguments=None):
        request = Envelope(version=VERSION, project=project, operation=operation, arguments=arguments or {})
        writer = None
        try:
            # Registered whole-project integration checks can spend up to 300s in OCI
            # in addition to source staging and the focused language checks.
            timeout = 420 if operation in {"checkout.run", "repository.verify"} else 75
            async with asyncio.timeout(timeout):
                reader, writer = await asyncio.open_unix_connection(self.socket, limit=FRAME_LIMIT)
                writer.write(encode(request.model_dump()))
                await writer.drain()
                payload = await reader.readline()
                if not payload.endswith(b"\n"):
                    raise ValueError("Incomplete broker reply")
                reply = json.loads(payload)
                if type(reply) is not dict or reply.get("version") != VERSION:
                    raise ValueError("Unsupported broker reply")
                if "error" in reply:
                    error = reply["error"]
                    raise ExecutionError(error["code"], error["message"])
                if type(reply.get("result")) is not dict:
                    raise ValueError("Missing broker result")
                return reply["result"]
        except (OSError, TimeoutError, ValueError, KeyError, TypeError, RecursionError) as error:
            raise ExecutionError("broker_unavailable", "The local execution broker is unavailable") from error
        finally:
            if writer is not None:
                writer.close()
