"""Bounded, read-only host probes and local inference inventory."""

from __future__ import annotations

import ctypes
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import httpx


MIB = 1024**2
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}")
CLOUD_TAG = re.compile(r"(?:^|[-._:/])cloud(?:$|[-._:/])", re.IGNORECASE)
ENGINE_COMMANDS = {"ollama": "ollama", "vllm": "vllm", "llama.cpp": "llama-server", "mlx": "mlx_lm.server"}


@dataclass(frozen=True)
class GPU:
    name: str
    backend: str
    total_mib: int | None = None
    available_mib: int | None = None
    cores: int | None = None
    load_percent: int | None = None


@dataclass(frozen=True)
class Hardware:
    os: str
    arch: str
    cpu: str | None = None
    logical_cores: int | None = None
    physical_cores: int | None = None
    ram_total_mib: int | None = None
    ram_available_mib: int | None = None
    unified_memory: bool | None = None
    gpus: tuple[GPU, ...] = ()
    disk_available_mib: int | None = None
    pressure: str | None = None
    thermal: str | None = None
    power: str | None = None
    battery_percent: int | None = None
    engine_commands: tuple[str, ...] = ()
    memory_limit_mib: int | None = None
    available_cores: int | None = None
    pressure_source: str | None = None
    swap_out_mib: int | None = None
    gpu_load_percent: int | None = None


@dataclass(frozen=True)
class ResidentModel:
    name: str
    size_mib: int
    vram_mib: int | None
    context_tokens: int | None


@dataclass(frozen=True)
class Inventory:
    installed: tuple[str, ...] | None = None
    loaded: tuple[ResidentModel, ...] | None = None
    weights: tuple[tuple[str, int], ...] = ()
    quantizations: tuple[tuple[str, str], ...] = ()


def _positive(value):
    try:
        return int(value) if int(value) > 0 else None
    except (TypeError, ValueError):
        return None


def _command(*args, timeout=0.7):
    try:
        return subprocess.run(
            args, check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", timeout=timeout,
            env={"PATH": os.environ.get("PATH", os.defpath), "LC_ALL": "C"},
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _read(path):
    try:
        with Path(path).open(encoding="utf-8", errors="replace") as stream:
            return stream.read(262_144)
    except OSError:
        return ""


def _disk_available(path):
    try:
        return shutil.disk_usage(path).free // MIB
    except OSError:
        return None


def _sysctl(name, *, numeric=False):
    try:
        query = ctypes.CDLL(None).sysctlbyname
        query.argtypes = (ctypes.c_char_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t),
                          ctypes.c_void_p, ctypes.c_size_t)
        query.restype = ctypes.c_int
        buffer = ctypes.create_string_buffer(256)
        size = ctypes.c_size_t(len(buffer))
        if query(name.encode(), buffer, ctypes.byref(size), None, 0) == 0:
            if numeric:
                return int.from_bytes(buffer.raw[:size.value], sys.byteorder)
            return buffer.value.decode(errors="replace") or None
    except (OSError, AttributeError):
        pass
    return None


def _mac_thermal():
    # Foundation's public ProcessInfo.thermalState is unprivileged and has no
    # calibration or hardware-specific temperature thresholds.
    try:
        _foundation = ctypes.CDLL("/System/Library/Frameworks/Foundation.framework/Foundation")
        objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
        for function in (objc.objc_getClass, objc.sel_registerName):
            function.argtypes = (ctypes.c_char_p,)
            function.restype = ctypes.c_void_p
        cls = objc.objc_getClass(b"NSProcessInfo")
        if not cls:
            return None
        send_object = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(("objc_msgSend", objc))
        send_integer = ctypes.CFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)(("objc_msgSend", objc))
        info = send_object(cls, objc.sel_registerName(b"processInfo"))
        return {0: "nominal", 1: "fair", 2: "serious", 3: "critical"}.get(
            send_integer(info, objc.sel_registerName(b"thermalState"))
        )
    except (OSError, AttributeError, TypeError):
        return None


def _mac_available(output):
    page = re.search(r"page size of (\d+) bytes", output)
    pages = dict(re.findall(r"Pages (free|inactive|speculative):\s+(\d+)\.", output))
    if not page or len(pages) != 3:
        return None
    # Reclaimable estimate from vm_stat. Compressor and wired memory are excluded.
    return sum(map(int, pages.values())) * int(page[1]) // MIB


def _mac_swap_out(output):
    page = re.search(r"page size of (\d+) bytes", output)
    swaps = re.search(r"^Swapouts:\s+(\d+)\.", output, re.MULTILINE)
    return int(page[1]) * int(swaps[1]) // MIB if page and swaps else None


def _mac_gpu_load():
    output = _command("/usr/sbin/ioreg", "-r", "-d", "1", "-c", "IOAccelerator")
    return max((int(value) for value in re.findall(r'"Device Utilization %"\s*=\s*(\d{1,3})', output)
                if int(value) <= 100), default=None)


def _linux_swap_out():
    match = re.search(r"^pswpout (\d+)$", _read("/proc/vmstat"), re.MULTILINE)
    return int(match[1]) * os.sysconf("SC_PAGE_SIZE") // MIB if match else None


def _mac_gpus(unified):
    raw = _command("/usr/sbin/system_profiler", "SPDisplaysDataType", "-json", timeout=1.5)
    try:
        rows = json.loads(raw)["SPDisplaysDataType"]
        return tuple(
            GPU(str(row.get("sppci_model") or row.get("_name") or "GPU")[:128],
                _mac_gpu_backend(row, unified),
                None if unified else _memory_label(row.get("spdisplays_vram")),
                cores=_positive(row.get("sppci_cores")))
            for row in rows if isinstance(row, dict)
        )
    except (ValueError, KeyError, TypeError):
        return ()


def _mac_gpu_backend(row, unified):
    metal = row.get("spdisplays_metal")
    # Some process contexts omit the Metal field even on the built-in Apple Silicon GPU.
    apple_silicon_gpu = unified and row.get("spdisplays_vendor") == "sppci_vendor_Apple"
    if metal == "spdisplays_supported" or (metal is None and apple_silicon_gpu):
        return "metal"
    return "unknown"


def _memory_label(value):
    m = re.fullmatch(r"(\d+)\s*(MB|GB)", str(value))
    return int(m[1]) * (1024 if m[2] == "GB" else 1) if m else None


def _mac_power(output):
    state = next((power for label, power in (("AC Power", "ac"), ("Battery Power", "battery"))
                  if f"'{label}'" in output), None)
    m = re.search(r"\b(\d{1,3})%;", output)
    return state, int(m[1]) if m and int(m[1]) <= 100 else None


def _linux_power():
    supplies = sorted(Path("/sys/class/power_supply").glob("*"))[:32]
    battery = None
    plugged, discharging = False, False
    for path in supplies:
        kind = _read(path / "type").strip()
        if kind == "Battery":
            capacity = _read(path / "capacity").strip()
            if re.fullmatch(r"\d{1,3}", capacity) and int(capacity) <= 100:
                battery = int(capacity)
            status = _read(path / "status").strip()
            discharging |= status == "Discharging"
            plugged |= status == "Charging"
        else:
            plugged |= _read(path / "online").strip() == "1"
    return "ac" if plugged else "battery" if discharging else None, battery


def _linux_meminfo(output):
    values = {key: int(kib) // 1024 for key, kib in
              re.findall(r"^(MemTotal|MemAvailable):\s+(\d+) kB$", output, re.MULTILINE)}
    return values.get("MemTotal"), values.get("MemAvailable")


def _linux_cgroup(memory, available):
    mounts = Path("/sys/fs/cgroup")
    match = re.search(r"^0::(/[^\n]*)$", _read("/proc/self/cgroup"), re.MULTILINE)
    nested = [mounts]
    if match and ".." not in Path(match[1]).parts:
        group = mounts / match[1].lstrip("/")
        nested = [group, *group.parents[:16]]
    limits = []
    for group in {mounts, *nested}:
        if group != mounts and mounts not in group.parents:
            continue
        limit = _positive(_read(group / "memory.max").strip())
        current = _read(group / "memory.current").strip()
        if limit is not None:
            limits.append(limit // MIB)
            if current.isdecimal():
                headroom = max(0, (limit - int(current)) // MIB)
                available = headroom if available is None else min(available, headroom)
    limit = min(limits, default=None)
    if limit is not None and memory is not None:
        limit = min(memory, limit)
    return limit, available


def _linux_gpus(*, measure_load=False):
    result = []
    fields = "name,memory.total,memory.free" + (",utilization.gpu" if measure_load else "")
    output = _command("nvidia-smi", "--query-gpu=" + fields,
                      "--format=csv,noheader,nounits", timeout=1.2)
    for line in output.splitlines()[:32]:
        parts = line.rsplit(",", 3 if measure_load else 2)
        load = None
        if measure_load and len(parts) == 4:
            value = parts.pop().strip()
            load = int(value) if value.isdecimal() and int(value) <= 100 else None
        if len(parts) == 3:
            label, total, free = (part.strip() for part in parts)
            result.append(GPU(label[:128], "cuda", _positive(total), int(free) if free.isdecimal() else None,
                              load_percent=load))
    for card in sorted(Path("/sys/class/drm").glob("card[0-9]*"))[:32]:
        if not re.fullmatch(r"card\d+", card.name):
            continue
        device = card / "device"
        total = _positive(_read(device / "mem_info_vram_total").strip())
        vendor = _read(device / "vendor").strip()
        pci_id = _read(device / "device").strip()
        label = {"0x1002": "AMD GPU", "0x8086": "Intel GPU", "0x10de": "NVIDIA GPU"}.get(vendor, "GPU")
        if re.fullmatch(r"0x[0-9a-f]{4}", pci_id):
            label += f" ({pci_id})"
        if vendor != "0x1002" or total is None:
            if vendor and (vendor != "0x10de" or not output.strip()):
                result.append(GPU(label, "unknown"))
            continue
        # AMD APUs may expose a small VRAM carveout backed by host memory. Treat
        # it as the only allocatable VRAM until an engine reports a larger pool.
        used = _read(device / "mem_info_vram_used").strip()
        load = _read(device / "gpu_busy_percent").strip() if measure_load else ""
        result.append(GPU(label, "rocm", total // MIB,
                          max(0, (total - int(used)) // MIB) if used.isdecimal() else None,
                          load_percent=int(load) if load.isdecimal() and int(load) <= 100 else None))
    return tuple(result)


def _linux_cpu(output):
    m = re.search(r"^(?:model name|Hardware)\s*:\s*(.+)$", output, re.MULTILINE)
    core_pairs = set()
    for block in output.split("\n\n"):
        package = re.search(r"^physical id\s*:\s*(\d+)$", block, re.MULTILINE)
        core = re.search(r"^core id\s*:\s*(\d+)$", block, re.MULTILINE)
        if package and core:
            core_pairs.add((package[1], core[1]))
    return m[1][:128] if m else None, len(core_pairs) or None


def _linux_thermal():
    warning = None
    for zone in sorted(Path("/sys/class/thermal").glob("thermal_zone*"))[:32]:
        kind = _read(zone / "type").lower()
        if not any(marker in kind for marker in ("cpu", "pkg", "soc", "gpu")):
            continue
        temperature = _positive(_read(zone / "temp").strip())
        if temperature is None:
            continue
        for point in sorted(zone.glob("trip_point_*_type"))[:32]:
            trip = _read(point).strip()
            threshold = _positive(_read(point.with_name(point.name.replace("_type", "_temp"))).strip())
            if trip not in {"active", "passive", "hot", "critical"} or threshold is None:
                continue
            if temperature >= threshold:
                if trip == "critical":
                    return "critical"
                warning = "serious" if trip == "hot" or warning == "serious" else "fair"
            elif warning is None:
                warning = "nominal"
    return warning


def _pressure(total, available, limit=None):
    if total is None or available is None or not total:
        return None
    capacity = min(total, limit) if limit is not None else total
    if available < max(512, capacity * 0.05):
        return "critical"
    if available < max(1_024, capacity * 0.15):
        return "constrained"
    return "normal"


def _linux_pressure(total, available, limit):
    headroom = _pressure(total, available, limit)
    source = "memory_headroom_estimate" if headroom is not None else None
    psi = _read("/proc/pressure/memory")
    full = re.search(r"^full avg10=(\d+(?:\.\d+)?) ", psi, re.MULTILINE)
    some = re.search(r"^some avg10=(\d+(?:\.\d+)?) ", psi, re.MULTILINE)
    if full and float(full[1]) >= 10:
        return "critical", "memory_psi"
    if some and float(some[1]) >= 10 and headroom != "critical":
        return "constrained", "memory_psi"
    return headroom, source


class NativeHardwareProbe:
    """Platform adapter callable. Unknown fields are None, serialized as JSON null."""

    def __init__(self, data_path=".", *, background=False):
        self.data_path = data_path
        self.background = background
        self._mac_displays: tuple[GPU, ...] | None = None

    def __call__(self):
        system, arch = platform.system(), platform.machine()
        common = dict(os=system, arch=arch, logical_cores=os.cpu_count(),
                      disk_available_mib=_disk_available(self.data_path),
                      engine_commands=tuple(name for name, binary in ENGINE_COMMANDS.items() if shutil.which(binary)))
        if system == "Darwin":
            cpu = _sysctl("machdep.cpu.brand_string")
            memory_bytes = _sysctl("hw.memsize", numeric=True)
            total = memory_bytes // MIB if memory_bytes else None
            unified = arch == "arm64" or bool(cpu and cpu.startswith("Apple "))
            if self._mac_displays is None:
                self._mac_displays = _mac_gpus(unified)
            vm = _command("/usr/bin/vm_stat")
            available = _mac_available(vm)
            power, battery = _mac_power(_command("/usr/bin/pmset", "-g", "batt"))
            return Hardware(**common, cpu=cpu, physical_cores=_sysctl("hw.physicalcpu", numeric=True),
                            ram_total_mib=total, ram_available_mib=available, unified_memory=unified,
                            gpus=self._mac_displays, pressure=_pressure(total, available),
                            pressure_source="vm_stat_headroom_estimate" if total and available is not None else None,
                            thermal=_mac_thermal(), power=power, battery_percent=battery,
                            swap_out_mib=_mac_swap_out(vm) if self.background else None,
                            gpu_load_percent=_mac_gpu_load() if self.background else None)
        if system == "Linux":
            total, available = _linux_meminfo(_read("/proc/meminfo"))
            limit, available = _linux_cgroup(total, available)
            cpu, physical_cores = _linux_cpu(_read("/proc/cpuinfo"))
            power, battery = _linux_power()
            pressure, pressure_source = _linux_pressure(total, available, limit)
            try:
                available_cores = len(os.sched_getaffinity(0))
            except (OSError, AttributeError):
                available_cores = None
            gpus = _linux_gpus(measure_load=self.background)
            return Hardware(**common, cpu=cpu, physical_cores=physical_cores,
                            ram_total_mib=total, ram_available_mib=available,
                            gpus=gpus, pressure=pressure, pressure_source=pressure_source,
                            thermal=_linux_thermal(), power=power, battery_percent=battery,
                            memory_limit_mib=limit, available_cores=available_cores,
                            swap_out_mib=_linux_swap_out() if self.background else None,
                            gpu_load_percent=max((gpu.load_percent for gpu in gpus if gpu.load_percent is not None),
                                                 default=None))
        return Hardware(**common)


def _local_inventory_rows(rows):
    for row in rows:
        if not isinstance(row, dict) or row.get("remote_host") or row.get("remote_model"):
            continue
        name = row.get("model") or row.get("name")
        if isinstance(name, str) and MODEL_ID.fullmatch(name) and not CLOUD_TAG.search(name):
            yield name, row


def _mib(value, *, accept_zero=False):
    if type(value) is int and (value > 0 or accept_zero and value == 0):
        return (value + MIB - 1) // MIB
    return None


class OllamaInventory:
    """Uses the administrator-validated engine URL. Never starts or fetches a model."""

    def __init__(self, endpoint, transport=None):
        self.endpoint = endpoint.removesuffix("/v1")
        self.transport = transport

    async def _rows(self, client, path):
        try:
            async with client.stream("GET", f"{self.endpoint}/api/{path}",
                                     headers={"Accept-Encoding": "identity"}) as response:
                if response.status_code != 200 or response.headers.get("content-encoding", "identity") != "identity":
                    return None
                payload = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(payload) + len(chunk) > 262_144:
                        return None
                    payload.extend(chunk)
            data = json.loads(payload)
            rows = data.get("models") if isinstance(data, dict) else None
            return list(_local_inventory_rows(rows)) if isinstance(rows, list) and len(rows) <= 1024 else None
        except (httpx.HTTPError, ValueError, RecursionError):
            return None

    async def __call__(self):
        async with httpx.AsyncClient(timeout=0.8, follow_redirects=False, trust_env=False,
                                     transport=self.transport) as client:
            installed = await self._rows(client, "tags")
            loaded = await self._rows(client, "ps")
        if installed is not None:
            installed = [(name, row) for name, row in installed if _mib(row.get("size")) is not None]
        return Inventory(
            None if installed is None else tuple(dict(installed)),
            None if loaded is None else tuple(
                ResidentModel(name, size, _mib(row.get("size_vram"), accept_zero=True),
                              _positive(row.get("context_length")))
                for name, row in loaded if (size := _mib(row.get("size"))) is not None
            ),
            tuple((name, size) for name, row in installed or () if (size := _mib(row.get("size"))) is not None),
            tuple((name, quant) for name, row in installed or ()
                  if isinstance(row.get("details"), dict)
                  and isinstance(quant := row["details"].get("quantization_level"), str)
                  and re.fullmatch(r"[A-Za-z0-9_.-]{1,32}", quant)),
        )
