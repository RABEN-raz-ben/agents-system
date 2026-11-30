"""Bounded local measurements. GPU polling is explicit in the benchmark CLI."""

import os
import resource
import shutil
import subprocess
import sys
import time


def snapshot():
    use = resource.getrusage(resource.RUSAGE_SELF)
    scale = 1024 * 1024 if sys.platform == "darwin" else 1024
    return {
        "cpu_seconds": round(use.ru_utime + use.ru_stime, 3),
        "process_peak_rss_mib": round(use.ru_maxrss / scale, 2),
        "cpu_count": os.cpu_count(),
        "load_1m": round(os.getloadavg()[0], 2),
        "sample_time": time.time(),
    }


def nvidia():
    binary = shutil.which("nvidia-smi")
    if binary:
        try:
            result = subprocess.run(
                [
                    binary,
                    "--query-gpu=index,name,utilization.gpu,memory.used,memory.total",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=3,
                check=True,
            )
            return result.stdout.strip().splitlines()
        except (OSError, subprocess.SubprocessError):
            pass
    return []
