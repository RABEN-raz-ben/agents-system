"""Local-only activity and resource admission for learning workers."""

import asyncio
import math
import platform
import re
from time import monotonic

from models.hardware import _command

from .learning_profiles import PROFILES
from .worker_tasks import hardware_summary


def _linux_idle_seconds():
    output = _command("loginctl", "list-sessions", "--no-legend", "--no-pager", timeout=.5)
    sessions = [line.split()[0] for line in output.splitlines() if line.strip()]
    if not sessions or len(sessions) > 8:
        return None
    idle = []
    for session in sessions:
        if not re.fullmatch(r"[a-zA-Z0-9]{1,24}", session):
            return None
        output = _command("loginctl", "show-session", session, "--no-pager", "-p", "Active", "-p", "Remote",
                          "-p", "Type", "-p", "IdleHint", "-p", "IdleSinceHintMonotonic", timeout=.25)
        fields = dict(line.split("=", 1) for line in output.splitlines() if "=" in line)
        if not {"Active", "Remote", "Type"} <= fields.keys():
            return None
        if fields["Active"] != "yes" or fields["Remote"] != "no" or fields["Type"] not in {"x11", "wayland"}:
            continue
        if fields.get("IdleHint") == "no":
            return 0
        since = fields.get("IdleSinceHintMonotonic", "")
        if fields.get("IdleHint") != "yes" or not since.isascii() or not since.isdecimal() or len(since) > 18:
            return None
        started = int(since) / 1_000_000
        now = monotonic()
        if not 0 < started <= now:
            return None
        idle.append(now - started)
    return min(idle, default=None)


def native_idle_seconds():
    """Read only a native idle timer, without observing individual input events."""
    system = platform.system()
    if system == "Darwin":
        output = _command("/usr/sbin/ioreg", "-r", "-d", "1", "-c", "IOHIDSystem")
        timers = re.findall(r'"HIDIdleTime"\s*=\s*(\d{1,20})\s*$', output, re.MULTILINE)
        return min(map(int, timers)) / 1_000_000_000 if timers else None
    if system == "Linux":
        return _linux_idle_seconds()
    return None


def host_block(profile_name, hardware, summary, *, active=False):
    profile = PROFILES[profile_name]
    if hardware.thermal in {"serious", "critical"}:
        return "thermal"
    if hardware.pressure in {"constrained", "critical"}:
        return "memory_pressure"
    if hardware.power == "battery" and (profile_name != "dedicated" or (hardware.battery_percent or 0) < 30):
        return "battery"
    ram = summary["available_ram_mib"]
    if ram is None or ram < profile.ram_mib:
        return "memory_headroom"
    vram = summary["available_vram_mib"]
    if hardware.unified_memory is not True and vram is not None and vram < 512:
        return "gpu_memory"
    # Utilization counters cannot distinguish this Worker from foreground usage.
    # Use them before acquiring a learning batch and keep safety sensors live during it.
    if not active:
        if (summary.get("load_percent") or 0) > profile.load_percent:
            return "host_busy"
        if (hardware.gpu_load_percent or 0) > profile.load_percent:
            return "gpu_busy"
    return None


class LearningGovernor:
    """Worker-owned measurements and recovery cooldown across multiple leases."""

    def __init__(self, probe, *, activity=native_idle_seconds, clock=monotonic,
                 interval=2, idle_seconds=90, recovery_seconds=15):
        self.probe = probe
        self.activity = activity
        self.clock = clock
        self.interval = interval
        self.idle_seconds = idle_seconds
        self.recovery_seconds = recovery_seconds
        self._last = float("-inf")
        self._last_swap = None
        self._swap_pressure = False
        self._blocked_until = {}
        self._busy_until = {}
        self._unconfirmed_stop_until = 0
        self._lock = asyncio.Lock()

    async def sample(self, *, force=False):
        async with self._lock:
            now = self.clock()
            if force or now - self._last >= self.interval:
                self.hardware, idle = await asyncio.gather(asyncio.to_thread(self.probe),
                                                          asyncio.to_thread(self.activity))
                self.summary = hardware_summary(self.hardware)
                if type(idle) not in (float, int) or not math.isfinite(idle) or idle < 0:
                    self.idle_reason = "idle_unknown"
                else:
                    self.idle_reason = "user_active" if idle < self.idle_seconds else None
                current = self.hardware.swap_out_mib
                threshold = max(32, 8 * (now - self._last))
                self._swap_pressure = (current is not None and self._last_swap is not None
                                       and current - self._last_swap >= threshold)
                self._last_swap = current
                self._last = now
        return self.hardware, self.summary

    def block(self, profile, *, idle_only, active=False):
        reason = (self.idle_reason if idle_only else None) or (
            "swap_pressure" if self._swap_pressure else host_block(profile, self.hardware, self.summary, active=active))
        now = self.clock()
        # Keep activity and hardware cooldown separate so an explicitly allowed
        # foreground-capable session does not inherit a different session's idle gate.
        key = (profile, idle_only)
        if reason:
            cooldowns = self._busy_until if reason in {"host_busy", "gpu_busy"} else self._blocked_until
            cooldowns[key] = now + self.recovery_seconds
            return reason
        if (now < self._blocked_until.get(key, 0) or now < self._unconfirmed_stop_until
                or not active and now < self._busy_until.get(key, 0)):
            return "cooldown"
        return None

    def defer_after_unconfirmed_stop(self, seconds):
        self._unconfirmed_stop_until = max(self._unconfirmed_stop_until, self.clock() + seconds)
