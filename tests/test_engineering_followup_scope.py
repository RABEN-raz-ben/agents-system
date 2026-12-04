"""Scope at conversation ingress when an automatic edit continues earlier project work."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from backend.conversations import send_message
from backend.schemas import ConversationMessage


class FollowupScopeTests(unittest.IsolatedAsyncioTestCase):
    async def test_previous_inspection_and_explicit_path_restrictions_survive_continuation(self):
        for original_scope, mode, paths in [
                ({"access": "inspect"}, "repository_inspect", None),
                ({"editable_paths": ["app.py"]}, "repository", ["app.py"])]:
            with self.subTest(original_scope=original_scope):
                records = Mock()
                records.conversation.return_value = {"runs": [{"id": "previous", "status": "completed",
                                                              "strategy": "repository"}]}
                records.run.return_value = {"plan": {"scope": original_scope}}
                broker = SimpleNamespace(strategies=AsyncMock(return_value=["repository"]))
                scheduler = SimpleNamespace(submit=AsyncMock())
                state = SimpleNamespace(store=SimpleNamespace(conversations=records), execution_broker=broker,
                                        conversation_runs=scheduler)
                request = SimpleNamespace(app=SimpleNamespace(state=state), state=SimpleNamespace(role="operator"))
                for prompt in ("Add an equipment field", "Fix the parser in this repo"):
                    records.run.reset_mock()
                    await send_message(request, "current", "thread", ConversationMessage(prompt=prompt))
                    records.run.assert_called_once_with("current", "thread", "previous")
                    self.assertEqual(scheduler.submit.await_args.kwargs["mode"], mode)
                    self.assertEqual(scheduler.submit.await_args.kwargs["editable_paths"], paths)
                await send_message(request, "current", "thread", ConversationMessage(
                    mode="repository", prompt="רק תסביר, אל תשנה קוד", editable_paths=["app.py"]))
                self.assertEqual(scheduler.submit.await_args.kwargs["mode"], "repository_inspect")
                self.assertIsNone(scheduler.submit.await_args.kwargs["editable_paths"])
                await send_message(request, "current", "thread", ConversationMessage(prompt="Just explain the call path"))
                self.assertEqual(scheduler.submit.await_args.kwargs["mode"], "repository_inspect")
