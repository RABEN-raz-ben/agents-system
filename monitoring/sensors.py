"""Host-level counters on the supported Linux and macOS runtimes."""

import ctypes
import os
import plistlib
import re
import shutil
import subprocess
import sys
from pathlib import Path
from xml.parsers.expat import ExpatError


MIB = 1024 ** 2


def local_command(argv):
    try:
        return subprocess.run(argv, capture_output=True, timeout=2, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return b""


def cpu_counters():
    """Return cumulative total and idle ticks across logical processors."""
    if sys.platform == "darwin":
        lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        cpu_load = (ctypes.c_uint32 * 4)()
        count = ctypes.c_uint32(len(cpu_load))
        # HOST_CPU_LOAD_INFO has user, system, idle and nice tick counters.
        port = lib.mach_host_self()
        try:
            if lib.host_statistics(port, 3, cpu_load, ctypes.byref(count)) == 0 and count.value == 4:
                return sum(cpu_load), cpu_load[2]
        finally:
            task = ctypes.c_uint32.in_dll(lib, "mach_task_self_").value
            lib.mach_port_deallocate(task, port)
    elif sys.platform.startswith("linux"):
        try:
            fields = Path("/proc/stat").read_text().splitlines()[0].split()
            values = list(map(int, fields[1:9]))
            return sum(values), values[3] + values[4]
        except (OSError, ValueError, IndexError):
            pass
    return None


def memory_reading():
    try:
        if sys.platform == "darwin":
            output = local_command(["/usr/bin/vm_stat"]).decode("ascii")
            page = os.sysconf("SC_PAGE_SIZE")
            total = os.sysconf("SC_PHYS_PAGES") * page
            pages = dict(re.findall(r"^(Pages [^:]+):\s+(\d+)\.", output, re.M))
            reclaimable = sum(int(pages[key]) for key in ("Pages free", "Pages inactive", "Pages speculative"))
            return round(total / MIB, 1), round((total - page * reclaimable) / MIB, 1)
        if sys.platform.startswith("linux"):
            rows = dict(re.findall(r"^(MemTotal|MemAvailable):\s+(\d+) kB", Path("/proc/meminfo").read_text(), re.M))
            total = int(rows["MemTotal"])
            return round(total / 1024, 1), round((total - int(rows["MemAvailable"])) / 1024, 1)
    except (OSError, KeyError, ValueError):
        pass
    return None, None


def thermal_reading(sys_class=Path("/sys/class")):
    """Retain thermal-zone and standard CPU driver names with each reading."""
    readings = {}
    inputs = []
    for device in sorted((sys_class / "thermal").glob("thermal_zone*"))[:64]:
        try:
            label = (device / "type").read_text().strip()[:60]
            inputs.append((f"{device.name}/{label}", device / "temp"))
        except OSError:
            continue
    for device in sorted((sys_class / "hwmon").glob("hwmon*"))[:64]:
        try:
            driver = (device / "name").read_text().strip()
        except OSError:
            continue
        if driver not in {"coretemp", "k10temp", "zenpower", "cpu_thermal"}:
            continue
        for sensor in sorted(device.glob("temp*_input"))[:128]:
            inputs.append((f"{device.name}/{driver}/{sensor.name}", sensor))
    for label, path in inputs:
        try:
            value = int(path.read_text().strip()) / 1000
            if -50 <= value <= 200:
                readings[label] = value
        except (ValueError, OSError):
            continue
    return readings


def _number(value):
    try:
        number = float(value)
        return number if 0 <= number < float("inf") else None
    except (TypeError, ValueError):
        return None


def nvidia():
    binary = shutil.which("nvidia-smi")
    if not binary:
        return []
    args = ["--query-gpu=index,name,utilization.gpu,memory.used,memory.total,temperature.gpu",
            "--format=csv,noheader,nounits"]
    devices = []
    for row in local_command([binary, *args]).decode(errors="replace").splitlines():
        try:
            index, fields = row.split(",", 1)
            name, busy, used, total, temp = fields.rsplit(",", 4)
            devices.append({"index": int(index), "name": name.strip(), "source": "nvidia-smi",
                            "utilization_pct": _number(busy), "used_mib": _number(used),
                            "total_mib": _number(total), "temperature_c": _number(temp),
                            "shared_in_use_mib": None})
        except ValueError:
            continue
    return devices


def apple_gpus():
    try:
        data = local_command(["/usr/sbin/ioreg", "-a", "-r", "-c", "AGXAccelerator", "-d", "1"])
        nodes = plistlib.loads(data)
    except (plistlib.InvalidFileException, ExpatError, ValueError):
        return []
    if not isinstance(nodes, list):
        return []
    devices = []
    for index, node in enumerate(nodes):
        if not isinstance(node, dict):
            continue
        stats = node.get("PerformanceStatistics", {})
        if not isinstance(stats, dict):
            stats = {}
        used = _number(stats.get("In use system memory"))
        name = node.get("model")
        devices.append({"index": index, "name": name if isinstance(name, str) else "Apple GPU",
                        "source": "ioreg", "utilization_pct": _number(stats.get("Device Utilization %")),
                        "shared_in_use_mib": round(used / MIB, 2) if used is not None else None,
                        "temperature_c": None, "used_mib": None, "total_mib": None})
    return devices


def gpu_reading():
    return apple_gpus() if sys.platform == "darwin" else nvidia()
