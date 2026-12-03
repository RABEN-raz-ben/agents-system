"""Host policy and event-loop-local admission for shared inference resources."""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass

from .budget import ModelError
from .hardware import Hardware, Inventory, NativeHardwareProbe, OllamaInventory


GIB_MIB = 1024
MODES = ("auto", "eco", "balanced", "performance", "maximum-intelligence")
ENGINES = ("auto", "ollama", "vllm", "llama.cpp", "mlx", "compatible")


@dataclass(frozen=True)
class Profile:
    label: str
    reference_mib: int
    calls: int


PROFILES = {
    "T0": Profile("Cloud Assisted", 0, 1),
    "T1": Profile("Lightweight", 16 * GIB_MIB, 1),
    "T2": Profile("Balanced", 24 * GIB_MIB, 2),
    "T3": Profile("Advanced", 48 * GIB_MIB, 3),
    "T4": Profile("Professional", 96 * GIB_MIB, 4),
    "T5": Profile("AI Server", 192 * GIB_MIB, 8),
}


def _minimum_known(values):
    values = tuple(value for value in values if value is not None)
    return min(values) if values else None


def _accelerator(hardware, engine):
    compatible = {
        "ollama": {"metal", "cuda", "rocm"}, "vllm": {"cuda", "rocm"},
        "mlx": {"metal"}, "llama.cpp": {"metal", "cuda", "rocm"},
        "auto": set(), "compatible": set(),
    }
    cards = tuple(gpu for gpu in hardware.gpus if gpu.backend in compatible[engine])
    if hardware.unified_memory and engine in {"ollama", "mlx", "llama.cpp"}:
        # Apple Silicon has one memory pool. A missing display probe does not
        # turn that pool into a dedicated GPU allocation.
        return "host", None
    with_vram = tuple(gpu for gpu in cards if gpu.total_mib is not None)
    gpu = max(with_vram, key=lambda card: (card.total_mib, card.available_mib or 0), default=None)
    return ("gpu", gpu) if gpu else (None, None)


def choose_profile(hardware, engine):
    """Account for accessible accelerator memory, host/cgroup headroom and CPU-only execution."""
    total = _minimum_known((hardware.ram_total_mib, hardware.memory_limit_mib))
    pool, gpu = _accelerator(hardware, engine)
    if pool == "gpu":
        total = _minimum_known((total, gpu.total_mib))
    if total is None:
        return "T0"
    if pool is None:
        # CPU-only default: a large RAM allocation cannot establish GPU-class
        # latency. CPU models may still use RAM within the live memory budget.
        total = min(total, PROFILES["T2"].reference_mib)
    if (hardware.available_cores or hardware.logical_cores or 1) < 4:
        total = min(total, PROFILES["T1"].reference_mib)
    return next(name for name, profile in reversed(PROFILES.items()) if total >= profile.reference_mib)


class ResourceUnavailable(ModelError):
    """A local model request cannot safely start within its limits."""


@dataclass(frozen=True)
class _Reservation:
    model: str
    pool: str
    weight: int
    extra_weight: int
    workspace: int


class ResourceManager:
    """One manager per serving gateway. Every local request reserves before dispatch."""

    def __init__(self, *, mode="auto", profile=None, memory_limit_mib=1_000_000,
                 engine="ollama", endpoint=None, parallel_limit=None, context_limit=None,
                 loaded_limit=1, engine_parallel=None, probe=None, inventory=None,
                 refresh_seconds=5, recovery_seconds=25):
        if mode not in MODES or profile is not None and profile not in PROFILES or engine not in ENGINES:
            raise ValueError("Invalid adaptive model mode, hardware profile or inference engine")
        if (type(memory_limit_mib) is not int or not 1 <= memory_limit_mib <= 1_000_000
                or parallel_limit is not None and (type(parallel_limit) is not int or not 1 <= parallel_limit <= 128)
                or context_limit is not None and (type(context_limit) is not int or not 256 <= context_limit <= 2_000_000)
                or engine_parallel is not None and (type(engine_parallel) is not int or not 1 <= engine_parallel <= 128)
                or type(loaded_limit) is not int or not 1 <= loaded_limit <= 128):
            raise ValueError("Invalid adaptive model resource limit")
        self.mode = mode
        self.profile_override = profile
        self.memory_limit_mib = memory_limit_mib
        self.engine = engine
        self.parallel_limit = parallel_limit
        self.context_limit = context_limit
        self.loaded_limit = loaded_limit
        self.engine_parallel = engine_parallel
        self._probe = probe or NativeHardwareProbe()
        self._inventory = inventory
        if inventory is None and endpoint and engine == "ollama":
            self._inventory = OllamaInventory(endpoint)
        self._refresh_seconds = refresh_seconds
        self._recovery_seconds = recovery_seconds
        self._hardware: Hardware | None = None
        self._models = Inventory()
        self._refreshed_at = float("-inf")
        self._health = "normal"
        self._recovery_since: float | None = None
        self._leases: dict[object, _Reservation] = {}
        self._changed = asyncio.Event()
        self._refresh_lock = asyncio.Lock()
        self._queued = 0

    @property
    def detected_profile(self):
        return choose_profile(self._hardware, self.engine) if self._hardware is not None else None

    @property
    def profile(self):
        detected = self.detected_profile
        override = self.profile_override
        if detected is None or override is None:
            return detected
        return min(detected, override)

    def _notify(self):
        self._changed.set()
        self._changed = asyncio.Event()

    async def refresh(self):
        async with self._refresh_lock:
            if time.monotonic() - self._refreshed_at < self._refresh_seconds:
                return
            self._hardware = await asyncio.to_thread(self._probe)
            if self._inventory:
                # Inventory may be absent or slow. Its absence cannot erase a
                # recent critical local reading or permit a cloud-only tag.
                try:
                    async with asyncio.timeout(2):
                        self._models = await self._inventory()
                except TimeoutError:
                    self._models = Inventory()
            now = time.monotonic()
            self._refreshed_at = now
            self._update_health(now)
            self._notify()

    def _update_health(self, now):
        hw = self._hardware
        if hw.pressure == "critical" or hw.thermal == "critical":
            observed = "critical"
        elif hw.pressure == "constrained" or hw.thermal in {"fair", "serious"}:
            observed = "constrained"
        else:
            observed = "normal"
        severity = {"normal": 0, "constrained": 1, "critical": 2}
        if severity[observed] >= severity[self._health]:
            self._health = observed
            self._recovery_since = None
        elif self._recovery_since is None:
            self._recovery_since = now
        elif now - self._recovery_since >= self._recovery_seconds:
            self._health = observed
            self._recovery_since = None

    @property
    def parallelism(self):
        if self.profile is None or self._health == "critical":
            return 0
        count = PROFILES[self.profile].calls
        on_battery = self._hardware.power == "battery"
        if self.mode == "eco" or self._health == "constrained" or on_battery and self.mode == "auto":
            count = 1
        if self.mode in {"auto", "balanced"}:
            count = max(1, (count + 1) // 2)
        if self._hardware.thermal == "serious":
            count = min(count, 1)
        return min(count, self.parallel_limit or count, self.engine_parallel or count)

    def installed(self, model):
        return None if self._models.installed is None else model in self._models.installed

    def loaded(self, model):
        return self._resident(model) is not None

    def _resident(self, model):
        return next((item for item in self._models.loaded or () if item.name == model), None)

    def _is_local(self, model):
        if self._inventory is None:
            # Compatible engines without an inventory API use operator-supplied names.
            return True
        return self.installed(model) is True or self.loaded(model)

    def _pool(self, execution):
        hardware = self._hardware
        pool, gpu = _accelerator(hardware, self.engine)
        if execution == "gpu" and pool is None:
            return None, None, None
        if pool == "gpu" and execution != "cpu":
            # A single GPU's memory is a bounded allocator. Concurrent CPU
            # inference cannot gain additional memory from this pool.
            return pool, gpu.total_mib, gpu.available_mib
        return "host", _minimum_known((hardware.ram_total_mib, hardware.memory_limit_mib)), hardware.ram_available_mib

    def _limits(self, execution):
        if self._hardware is None or self.parallelism <= 0:
            return None, 0, 0
        pool, total, available = self._pool(execution)
        if not total or available is None:
            # An unmeasured pool cannot demonstrate safe admission in adaptive mode.
            return pool, 0, 0
        if pool == "gpu":
            reserve = min(2 * GIB_MIB, max(512, total // 20))
        else:
            reserve = max(GIB_MIB, total // 8)
        ratio = {"auto": 85, "eco": 65, "balanced": 85, "performance": 90,
                 "maximum-intelligence": 90}[self.mode]
        cap = min(total - reserve, total * ratio // 100, self.memory_limit_mib)
        if self.profile_override and self.profile_override < self.detected_profile:
            # An override can only constrain the automatic result.
            next_tier = f"T{int(self.profile_override[1]) + 1}"
            cap = min(cap, PROFILES[next_tier].reference_mib * ratio // 100)
        if self._health == "constrained":
            cap = min(cap, total // 2)
        headroom = max(0, available - reserve)
        if pool == "gpu" and self._hardware.ram_available_mib is not None:
            # GPU serving still has a host process, so avoid new starts with no
            # host workspace even if the card is mostly empty.
            headroom = min(headroom, max(0, self._hardware.ram_available_mib - 1024) * 4)
        return pool, max(0, cap), headroom

    def _reservation(self, model, weight_mib, context_tokens, kv_mib_per_1k, execution):
        if (type(weight_mib) is not int or weight_mib <= 0 or type(context_tokens) is not int
                or context_tokens < 1 or not 0 <= kv_mib_per_1k <= 32768
                or self.context_limit is not None and context_tokens > self.context_limit):
            return None
        pool, cap, headroom = self._limits(execution)
        if pool is None:
            return None
        resident = self._resident(model)
        observed_weights = dict(self._models.weights).get(model, 0)
        # Disk inventory is an observed lower bound, useful if a configured tag
        # has grown or points to a heavier quantization.
        weight = max(weight_mib, observed_weights)
        resident_context = resident.context_tokens if resident else None
        # Some runners pre-allocate Context x Parallel even with one active call.
        # A larger observed context is also retained as a floor.
        context = max(max(context_tokens, self.context_limit or 0) * (self.engine_parallel or 1),
                      resident_context or 0)
        if resident:
            weight = max(weight, resident.size_mib)
        workspace = 256 + (context * kv_mib_per_1k + 1023) // 1024
        credit = 0
        if resident and time.monotonic() - self._refreshed_at < self._refresh_seconds:
            if pool == "host" and self._hardware.unified_memory:
                credit = observed_weights
            elif pool == "gpu" and len(self._hardware.gpus) == 1 and resident.vram_mib == resident.size_mib:
                credit = observed_weights
            elif pool == "host" and resident.vram_mib == 0:
                credit = observed_weights
        lease = _Reservation(model, pool, weight, max(0, weight - credit), workspace)
        if weight + workspace > cap or lease.extra_weight + workspace > headroom:
            return None
        return lease

    def fits(self, model, weight_mib, context_tokens, kv_mib_per_1k=128, *, execution="auto"):
        """Suitability independent of the current queue. A lease still runs the atomic check."""
        if not self._is_local(model):
            return False
        return self._reservation(model, weight_mib, context_tokens, kv_mib_per_1k, execution) is not None

    def _has_capacity(self, requested, execution):
        if len(self._leases) >= self.parallelism:
            return False
        if any(lease.pool != requested.pool for lease in self._leases.values()):
            return False
        distinct = {(item.model, item.pool) for item in self._leases.values()}
        if (requested.model, requested.pool) not in distinct and len(distinct) >= self.loaded_limit:
            return False
        _, cap, headroom = self._limits(execution)
        pool_leases = [lease for lease in self._leases.values() if lease.pool == requested.pool]
        weights, pending = {}, {}
        workspace = 0
        for lease in [*pool_leases, requested]:
            weights[lease.model] = max(weights.get(lease.model, 0), lease.weight)
            pending[lease.model] = max(pending.get(lease.model, 0), lease.extra_weight)
            workspace += lease.workspace
        return sum(weights.values()) + workspace <= cap and sum(pending.values()) + workspace <= headroom

    @asynccontextmanager
    async def reserve(self, model, weight_mib, context_tokens, kv_mib_per_1k=128, *, deadline, execution="auto"):
        ticket = object()
        self._queued += 1
        try:
            try:
                async with asyncio.timeout(max(0, deadline - time.monotonic())):
                    while True:
                        await self.refresh()
                        if time.monotonic() >= deadline:
                            raise ResourceUnavailable("Local model resource queue deadline reached")
                        lease = self._reservation(model, weight_mib, context_tokens, kv_mib_per_1k, execution)
                        if not self._is_local(model) or lease is None:
                            raise ResourceUnavailable("Local model does not fit current resources")
                        if self._has_capacity(lease, execution):
                            self._leases[ticket] = lease
                            break
                        await self._changed.wait()
            except TimeoutError:
                raise ResourceUnavailable("Local model resource queue deadline reached") from None
        finally:
            self._queued -= 1
        try:
            yield
        finally:
            del self._leases[ticket]
            self._notify()

    def describe(self):
        if self._hardware:
            pool, cap, headroom = self._limits("auto")
        else:
            pool, cap, headroom = None, 0, 0
        return {
            "hardware": asdict(self._hardware) if self._hardware is not None else None,
            "detected_profile": self.detected_profile, "profile": self.profile,
            "profile_label": PROFILES[self.profile].label if self.profile else None,
            "profile_override": self.profile_override, "mode": self.mode,
            "health": self._health if self._hardware else None,
            "engine": self.engine, "context_limit": self.context_limit, "engine_parallel": self.engine_parallel,
            "parallelism": self.parallelism, "parallel_limit": self.parallel_limit,
            "loaded_limit": self.loaded_limit, "active": len(self._leases), "queued": self._queued,
            "memory_pool": pool, "model_limit_mib": cap, "current_headroom_mib": headroom,
            "installed": self._models.installed,
            "loaded": None if self._models.loaded is None else [asdict(item) for item in self._models.loaded],
            "inventory_weights_mib": dict(self._models.weights),
            "inventory_quantizations": dict(self._models.quantizations),
        }
