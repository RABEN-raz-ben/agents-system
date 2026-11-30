"""Read bounded host hardware samples. Run on the model host for physical readings."""

import argparse
import asyncio
import json
import platform
from pathlib import Path

from monitoring.report import measure_host, resources


async def diagnose(args):
    async with measure_host(args.gpu, args.storage_path) as samples:
        await asyncio.sleep(args.seconds)
    return {"platform": platform.platform(), "gpu_polling": args.gpu,
            "storage_path": str(args.storage_path.absolute()), "resources": resources(samples)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, choices=range(1, 61), default=2, metavar="1..60")
    parser.add_argument("--gpu", action="store_true")
    parser.add_argument("--storage-path", type=Path, default=Path("."))
    print(json.dumps(asyncio.run(diagnose(parser.parse_args())), indent=2))
