"""Fixture and transport validation for hardware-adaptive model admission."""

import asyncio
import time
import unittest

import httpx

from models.hardware import (GPU, Hardware, Inventory, MIB, OllamaInventory, ResidentModel,
                             _linux_meminfo, _mac_available, _mac_gpu_backend)
from models.resources import ResourceManager, ResourceUnavailable, choose_profile


def mac(total=65536, available=44000, **overrides):
    fields = dict(os="Darwin", arch="arm64", cpu="fixture", logical_cores=16,
                  ram_total_mib=total, ram_available_mib=available, unified_memory=True,
                  gpus=(GPU("Fixture GPU", "metal"),), thermal="nominal", pressure="normal", power="ac")
    return Hardware(**(fields | overrides))


class ProfileFixtures(unittest.TestCase):
    def test_metal_capability_when_profiler_omits_apple_silicon_field(self):
        row = {"spdisplays_vendor": "sppci_vendor_Apple"}
        self.assertEqual(_mac_gpu_backend(row, True), "metal")
        self.assertEqual(_mac_gpu_backend(row, False), "unknown")
        self.assertEqual(_mac_gpu_backend(row | {"spdisplays_metal": "unsupported"}, True), "unknown")

    def test_every_reference_tier_on_unified_memory(self):
        for gib, expected in [(8, "T0"), (16, "T1"), (24, "T2"), (48, "T3"), (96, "T4"), (192, "T5")]:
            with self.subTest(gib=gib):
                self.assertEqual(choose_profile(mac(total=gib * 1024), "ollama"), expected)

    def test_discrete_cards_do_not_pool_vram(self):
        host = Hardware("Linux", "x86_64", logical_cores=48, ram_total_mib=256 * 1024,
                        ram_available_mib=200 * 1024, gpus=(GPU("GPU A", "cuda", 12 * 1024, 10 * 1024),
                                                           GPU("GPU B", "cuda", 12 * 1024, 10 * 1024)))
        self.assertEqual(choose_profile(host, "ollama"), "T0")
        self.assertEqual(choose_profile(host, "compatible"), "T2")

    def test_cgroup_and_cpu_limit_count_towards_profile(self):
        self.assertEqual(choose_profile(mac(memory_limit_mib=32 * 1024), "ollama"), "T2")
        self.assertEqual(choose_profile(mac(available_cores=2), "ollama"), "T1")

    def test_missing_sensors_and_probe_parsing(self):
        self.assertEqual(choose_profile(Hardware("Windows", "AMD64"), "compatible"), "T0")
        self.assertEqual(_linux_meminfo("MemTotal: 16384 kB\nMemAvailable: 8192 kB\n"), (16, 8))
        self.assertEqual(_linux_meminfo("MemTotal: 16384 kB\n"), (16, None))
        self.assertEqual(_mac_available("unexpected output"), None)
        self.assertEqual(_mac_available("Statistics: (page size of 16384 bytes)\n"
                                        "Pages free: 64.\nPages inactive: 192.\nPages speculative: 64."), 5)


class AdmissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_pressure_downshift_and_hysteresis(self):
        readings = [mac(), mac(available=512, pressure="critical"), mac(), mac()]
        manager = ResourceManager(probe=lambda: readings.pop(0), refresh_seconds=0, recovery_seconds=0)
        await manager.refresh()
        self.assertEqual(manager.profile, "T3")
        self.assertTrue(manager.fits("medium", 12_000, 4096))
        await manager.refresh()
        self.assertEqual(manager.parallelism, 0)
        self.assertFalse(manager.fits("small", 2048, 4096))
        await manager.refresh()
        self.assertEqual(manager.parallelism, 0)
        await manager.refresh()
        self.assertGreater(manager.parallelism, 0)

    async def test_unknown_sensors_keep_measured_memory_usable(self):
        manager = ResourceManager(probe=lambda: mac(thermal=None, power=None, pressure=None))
        await manager.refresh()
        self.assertTrue(manager.fits("small", 2048, 4096))
        unknown = ResourceManager(probe=lambda: mac(available=None, thermal=None, pressure=None))
        await unknown.refresh()
        self.assertFalse(unknown.fits("small", 2048, 4096))

    async def test_overrides_reduce_admission_and_engine_context_is_reserved(self):
        manager = ResourceManager(probe=mac, profile="T1", memory_limit_mib=8_000, context_limit=16_384)
        await manager.refresh()
        self.assertEqual(manager.detected_profile, "T3")
        self.assertEqual(manager.profile, "T1")
        self.assertEqual(manager.describe()["model_limit_mib"], 8_000)
        self.assertTrue(manager.fits("small", 4_000, 1024))
        self.assertFalse(manager.fits("medium", 6_000, 1024))
        self.assertFalse(manager.fits("small", 4_000, 16_385))
        upgrade = ResourceManager(probe=mac, profile="T5")
        await upgrade.refresh()
        self.assertEqual(upgrade.profile, "T3")

    async def test_live_memory_is_independent_of_installed_capacity(self):
        manager = ResourceManager(probe=lambda: mac(available=11264))
        await manager.refresh()
        self.assertTrue(manager.fits("small", 2_000, 2048))
        self.assertFalse(manager.fits("medium", 8_000, 2048))

    async def test_declared_engine_parallelism_sets_a_kv_memory_floor(self):
        manager = ResourceManager(probe=mac, memory_limit_mib=6_500,
                                  context_limit=4096, engine_parallel=4)
        await manager.refresh()
        self.assertEqual(manager.describe()["engine_parallel"], 4)
        self.assertTrue(manager.fits("small", 4000, 1024))
        self.assertFalse(manager.fits("slightly-bigger", 4500, 1024))

    async def test_shared_reservations_bound_memory_and_cancel_cleanly(self):
        manager = ResourceManager(mode="performance", probe=lambda: mac(available=19_500),
                                  parallel_limit=3, loaded_limit=3)
        deadline = time.monotonic() + 5
        entered = asyncio.Event()
        release = asyncio.Event()
        queued_entered = asyncio.Event()

        async def occupy():
            async with manager.reserve("first", 7_000, 4096, deadline=deadline):
                entered.set()
                await release.wait()

        async def wait_for_space(model):
            async with manager.reserve(model, 7_000, 4096, deadline=deadline):
                queued_entered.set()

        current = asyncio.create_task(occupy())
        await entered.wait()
        waiters = []
        try:
            waiter = asyncio.create_task(wait_for_space("second"))
            waiters.append(waiter)
            await asyncio.sleep(0)
            self.assertFalse(queued_entered.is_set())
            self.assertEqual(manager.describe()["queued"], 1)
            waiter.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiter
            self.assertEqual(manager.describe()["queued"], 0)
            waiter = asyncio.create_task(wait_for_space("third"))
            waiters.append(waiter)
            await asyncio.sleep(0)
            current.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await current
            await waiter
            self.assertTrue(queued_entered.is_set())
            self.assertEqual(manager.describe()["active"], 0)
        finally:
            release.set()
            await asyncio.gather(current, *waiters, return_exceptions=True)

    async def test_queue_limit_deadline_precedes_dispatch(self):
        manager = ResourceManager(mode="eco", probe=mac)
        deadline = time.monotonic() + 5
        async with manager.reserve("small", 4000, 4096, deadline=deadline):
            with self.assertRaisesRegex(ResourceUnavailable, "queue deadline"):
                async with manager.reserve("small", 4000, 4096, deadline=time.monotonic() + 0.01):
                    self.fail("Over-parallel request entered")
        with self.assertRaisesRegex(ResourceUnavailable, "queue deadline"):
            async with manager.reserve("small", 4000, 4096, deadline=time.monotonic() - 0.01):
                self.fail("Expired request entered")

    async def test_residency_is_not_shared_across_different_models(self):
        async def inventory():
            return Inventory(("loaded", "small"), (ResidentModel("loaded", 14_000, 14_000, 4096),),
                             (("loaded", 14_000), ("small", 2_000)))

        manager = ResourceManager(probe=lambda: mac(available=11264), inventory=inventory)
        await manager.refresh()
        self.assertTrue(manager.loaded("loaded"))
        self.assertTrue(manager.fits("loaded", 14_000, 4096))
        self.assertFalse(manager.fits("small", 5_000, 4096))
        self.assertFalse(manager.fits("missing", 1500, 4096))

    async def test_inventory_error_disallows_unverified_ollama_names(self):
        async def unavailable():
            return Inventory()

        manager = ResourceManager(probe=mac, inventory=unavailable)
        await manager.refresh()
        self.assertIsNone(manager.installed("small"))
        self.assertFalse(manager.fits("small", 2000, 4096))


class EngineInventoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_inventory_reads_local_observations_only(self):
        routes = []

        def dispatch(request):
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.url.host, "127.0.0.1")
            routes.append(request.url.path)
            if request.url.path == "/api/tags":
                return httpx.Response(200, json={"models": [
                    {"name": "local:7b", "size": 4500 * MIB, "details": {"quantization_level": "Q4_K_M"}},
                    {"name": "remote:latest", "size": MIB, "remote_host": "https://example.com"},
                    {"name": "serving:cloud", "size": MIB},
                    {"name": "empty:latest", "size": 0},
                ]})
            return httpx.Response(200, json={"models": [
                {"name": "local:7b", "size": 6500 * MIB, "size_vram": 6500 * MIB, "context_length": 8192},
                {"name": "another:latest", "size": MIB, "remote_model": "foreign"},
            ]})

        inventory = OllamaInventory("http://127.0.0.1:11434/v1", transport=httpx.MockTransport(dispatch))
        result = await inventory()
        self.assertEqual(routes, ["/api/tags", "/api/ps"])
        self.assertEqual(result.installed, ("local:7b",))
        self.assertEqual(result.loaded, (ResidentModel("local:7b", 6500, 6500, 8192),))
        self.assertEqual(result.weights, (("local:7b", 4500),))
        self.assertEqual(result.quantizations, (("local:7b", "Q4_K_M"),))

    async def test_refuses_redirects(self):
        def redirect(request):
            self.assertEqual(request.url.host, "127.0.0.1")
            return httpx.Response(307, headers={"Location": "https://example.com/api/tags"})

        inventory = OllamaInventory("http://127.0.0.1:11434/v1", transport=httpx.MockTransport(redirect))
        self.assertEqual(await inventory(), Inventory())
