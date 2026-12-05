import asyncio
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, Mock, patch

from relay_cluster.client import CoordinatorUnavailable
from relay_cluster.personal_learning_worker import CONTROL_PATH, supervise, worker_environment
from scripts.install_personal_learning import launch_agent


class PersonalLearningWorkerTest(unittest.IsolatedAsyncioTestCase):
    async def test_off_poll_does_not_start_worker(self):
        client = Mock(call=AsyncMock(return_value={"enabled": False}))
        start = AsyncMock()
        await supervise(client, start, asyncio.Event())
        start.assert_not_awaited()
        client.call.assert_awaited_once_with("POST", CONTROL_PATH, {"running": False})

    async def test_stop_drains_existing_worker_and_reports_exit(self):
        client = Mock(call=AsyncMock(side_effect=[
            {"enabled": True}, {"enabled": False}, {"enabled": False}, {"enabled": False}
        ]))
        process = Mock(returncode=None, wait=AsyncMock(return_value=0))
        start = AsyncMock(return_value=process)
        await supervise(client, start, asyncio.Event())
        start.assert_awaited_once()
        process.terminate.assert_called_once()
        process.wait.assert_awaited_once()
        process.kill.assert_not_called()
        self.assertEqual([call.args[-1]["running"] for call in client.call.await_args_list],
                         [False, True, True, False])

    async def test_network_failure_drains_worker(self):
        client = Mock(call=AsyncMock(side_effect=[
            {"enabled": True}, CoordinatorUnavailable("offline"),
            CoordinatorUnavailable("offline"), CoordinatorUnavailable("offline")
        ]))
        process = Mock(returncode=None, wait=AsyncMock(return_value=0))
        with self.assertRaises(CoordinatorUnavailable):
            await supervise(client, AsyncMock(return_value=process), asyncio.Event())
        process.terminate.assert_called_once()
        process.wait.assert_awaited_once()

    async def test_graceful_stop_waits_for_child_to_save_result(self):
        coordinator = Mock(call=AsyncMock(side_effect=[
            {"enabled": True}, {"enabled": False}, {"enabled": False}, {"enabled": False},
        ]))
        children = []

        async def start():
            code = """import signal, sys, time
def stop(*_):
    print('result saved', flush=True)
    sys.exit(0)
signal.signal(signal.SIGTERM, stop)
print('ready', flush=True)
time.sleep(10)
"""
            child = await asyncio.create_subprocess_exec(
                sys.executable, "-c", code, stdout=asyncio.subprocess.PIPE)
            children.append(child)
            self.assertEqual(await asyncio.wait_for(child.stdout.readline(), 5), b"ready\n")
            return child

        try:
            await supervise(coordinator, start, asyncio.Event())
            child, = children
            self.assertEqual(child.returncode, 0)
            self.assertEqual(await child.stdout.read(), b"result saved\n")
        finally:
            for child in children:
                if child.returncode is None:
                    child.kill()
                    await child.wait()

    def test_worker_environment_uses_only_the_loopback_model(self):
        config = {"origin": "https://relay.example", "worker_id": "my-worker", "token": "secret"}
        with patch.dict("os.environ", {"RELAY_WORKER_MODELS": "other", "OPENAI_API_KEY": "hidden"}):
            env = worker_environment(config)
        self.assertEqual(env["RELAY_WORKER_MODELS"], "qwen2.5:7b")
        self.assertEqual(env["RELAY_WORKER_MODEL_URL"], "http://127.0.0.1:11434/v1")
        self.assertNotIn("OPENAI_API_KEY", env)

    def test_launch_agent_rechecks_without_keep_alive(self):
        plist = launch_agent(Path("/runtime"), Path("/config"), Path("/log"))
        self.assertEqual(plist["StartInterval"], 60)
        self.assertTrue(plist["RunAtLoad"])
        self.assertNotIn("KeepAlive", plist)
