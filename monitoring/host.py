"""Bounded local measurements, scoped to the host running this process."""

import os
import resource
import shutil
import sys
import time

from .sensors import MIB, memory_reading, thermal_reading


def snapshot():
    use = resource.getrusage(resource.RUSAGE_SELF)
    scale = MIB if sys.platform == "darwin" else 1024
    return {
        "cpu_seconds": round(use.ru_utime + use.ru_stime, 3),
        "process_peak_rss_mib": round(use.ru_maxrss / scale, 2),
        "cpu_count": os.cpu_count(),
        "load_1m": round(os.getloadavg()[0], 2),
        "sample_time": time.time(),
    }


def system_reading(storage_path="."):
    total, used = memory_reading()
    try:
        disk = shutil.disk_usage(storage_path)
        disk_total, disk_free = round(disk.total / MIB, 1), round(disk.free / MIB, 1)
    except OSError:
        disk_total = disk_free = None
    return {
        "system_ram_total_mib": total,
        "system_used_ram_mib": used,
        "filesystem_total_mib": disk_total,
        "filesystem_free_mib": disk_free,
        "sensor_temperatures_c": thermal_reading(),
        "sample_time": time.time(),
    }
