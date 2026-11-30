"""Sample local hardware counters without privileges or external monitoring services."""

import asyncio
from contextlib import asynccontextmanager

from .host import snapshot, system_reading
from .sensors import cpu_counters, gpu_reading


def host_reading(gpu, storage_path="."):
    return {**system_reading(storage_path), "client": snapshot(), "cpu": cpu_counters(),
            "gpus": gpu_reading() if gpu else []}


async def sample_host(done, samples, gpu, storage_path):
    while not done.is_set():
        try:
            await asyncio.wait_for(done.wait(), timeout=.5)
        except TimeoutError:
            samples.append(await asyncio.to_thread(host_reading, gpu, storage_path))


def resources(samples):
    first, last = samples[0], samples[-1]
    cpu_pct = None
    if first["cpu"] and last["cpu"]:
        ticks = last["cpu"][0] - first["cpu"][0]
        if ticks > 0 and 0 <= last["cpu"][1] - first["cpu"][1] <= ticks:
            cpu_pct = round((1 - (last["cpu"][1] - first["cpu"][1]) / ticks) * 100, 1)
    devices = {}
    temperatures = {}
    for sample in samples:
        for sensor, value in sample["sensor_temperatures_c"].items():
            temperatures[sensor] = max(value, temperatures.get(sensor, value))
        for gpu in sample["gpus"]:
            key = gpu["source"], gpu["index"]
            entry = devices.setdefault(key, gpu.copy())
            for field in ("utilization_pct", "used_mib", "shared_in_use_mib", "temperature_c", "total_mib"):
                value = gpu[field]
                if value is not None and (entry[field] is None or entry[field] < value):
                    entry[field] = value
    peaks = [devices[key] for key in sorted(devices)]
    return {
        "samples": len(samples),
        "logical_cpus": last["client"]["cpu_count"],
        "client_cpu_seconds": round(last["client"]["cpu_seconds"] - first["client"]["cpu_seconds"], 3),
        "client_process_lifetime_peak_rss_mib": last["client"]["process_peak_rss_mib"],
        "system_load_1m_end": last["client"]["load_1m"],
        "system_cpu_busy_pct": cpu_pct,
        "system_peak_used_ram_mib": max((s["system_used_ram_mib"] for s in samples
                                         if s["system_used_ram_mib"] is not None), default=None),
        "system_ram_total_mib": last["system_ram_total_mib"],
        "filesystem_total_mib": last["filesystem_total_mib"],
        "filesystem_min_free_mib": min((s["filesystem_free_mib"] for s in samples
                                        if s["filesystem_free_mib"] is not None), default=None),
        "sensor_temperature_peaks_c": temperatures,
        "gpu_observed_peaks": peaks,
        "nvidia_observed_peaks": [gpu for gpu in peaks if gpu["source"] == "nvidia-smi"],
    }


@asynccontextmanager
async def measure_host(gpu, storage_path="."):
    done = asyncio.Event()
    samples = [await asyncio.to_thread(host_reading, gpu, storage_path)]
    sampler = asyncio.create_task(sample_host(done, samples, gpu, storage_path))
    try:
        yield samples
    finally:
        done.set()
        await sampler
        samples.append(await asyncio.to_thread(host_reading, gpu, storage_path))
