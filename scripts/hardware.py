"""Inspect Relay inference configuration and live host status without generating text."""

import asyncio
import json
import os
from dataclasses import asdict

from models import Gateway
from models.hardware import NativeHardwareProbe
from models.resources import choose_profile
from scripts.config import load_env


async def inspect(env):
    gateway = Gateway.from_env(env)
    if not gateway.resources:
        # Probe the host even when the operator selected a fixed or simulated route.
        hardware = await asyncio.to_thread(NativeHardwareProbe())
        return gateway.describe() | {"host_probe": asdict(hardware),
                                     "cpu_reference_profile": choose_profile(hardware, "compatible")}
    await gateway.refresh_hardware()
    return gateway.describe()


def main():
    load_env()
    print(json.dumps(asyncio.run(inspect(os.environ)), indent=2))


if __name__ == "__main__":
    main()
