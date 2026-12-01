"""Offline HTTP evidence for the local managed CRM evaluator. No inference takes place."""

import asyncio
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

import httpx

from scripts import accept_managed_crm as gate
from scripts.acceptance_profile import AcceptanceProfile


PROFILE = AcceptanceProfile(model="fixture-alternative:7b")
PIN = ("sha256:" + "a" * 64, "installed")
RUN = "d" * 32
CHAT = "/api/projects/fixture/conversations/" + "c" * 32
PRIVATE = "private-fixture-value"


def completed():
    source = {"provider": "local", "model": PROFILE.model, "role": "software_engineer", "simulated": False}
    usage = {"calls": 1, "uncertain_calls": 0, "input_tokens": 6, "output_tokens": 4, "total_tokens": 10,
             "cost_usd": 0.0, "pending_calls": 0, "reserved_tokens": 0, "reserved_input_tokens": 0,
             "reserved_output_tokens": 0, "reserved_cost_usd": 0.0}
    application = {"candidate_revision": "1" * 64, "base_revision": None, "provenance": [source],
                   "tests": {"total": 2, "passed": 2, "failed": 0}}
    row = {"id": RUN, "project": "fixture", "conversation": "c" * 32, "status": "completed",
           "strategy": "application", "result": {"answer": PRIVATE, "simulated": False, "application": application},
           "usage": usage}
    detail = {**source, "node_id": "application", "agent": "software_engineer", "input_tokens": 6,
              "output_tokens": 4, "cost_usd": 0.0}
    events = [{"id": 3, "kind": "model.call", "detail": detail},
              {"id": 4, "kind": "run.status", "detail": {"status": "completed"}}]
    return row, events


class ManagedModelProofTests(unittest.IsolatedAsyncioTestCase):
    async def submit(self, row, events, *, pins=(PIN, PIN), ack=None):
        self.observation = {"submitted": False}
        self.posts = 0

        def dispatch(request):
            path = request.url.path
            if request.method == "POST" and path == CHAT + "/messages":
                self.posts += 1
                if isinstance(ack, BaseException):
                    raise ack
                return httpx.Response(202, json=ack if ack is not None else {"id": RUN})
            if path == CHAT + "/runs/" + RUN:
                response = row
            elif path == CHAT + "/runs/" + RUN + "/events":
                response = events
            else:
                self.fail("Unexpected route")
            if isinstance(response, BaseException):
                raise response
            return httpx.Response(200, json=response)

        with patch.object(AcceptanceProfile, "inventory", side_effect=pins):
            async with httpx.AsyncClient(base_url="http://relay.invalid", transport=httpx.MockTransport(dispatch)) as relay:
                return await gate.submit_turn(relay, CHAT, PRIVATE, self.observation, PIN, PROFILE)

    async def test_selected_model_and_both_durable_call_counts(self):
        for n in (1, 2):
            row, events = completed()
            if n == 2:
                app = row["result"]["application"]
                app["provenance"] += deepcopy(app["provenance"])
                row["usage"].update(calls=2, input_tokens=12, output_tokens=8, total_tokens=20)
                events.insert(0, {**deepcopy(events[0]), "id": 2})
                events[0]["detail"].update(usage_estimated=True, truncated=False)
                events[1]["detail"].update(usage_estimated=True, truncated=True)
            with self.subTest(n=n):
                proof = await self.submit(row, events)
                self.assertEqual(proof, {"base_revision": None, "candidate_revision": "1" * 64})
                self.assertEqual(self.observation["model_replies"], n)
                expected_flags = (None, None) if n == 1 else (2, 1)
                self.assertEqual((self.observation["estimated_replies"], self.observation["truncated_replies"]),
                                 expected_flags)
                self.assertEqual(self.observation["accounted_tokens"], n * 10)
                self.assertEqual(self.observation["confirmed_response_model"], PROFILE.model)
                self.assertEqual(self.observation["pinned_model_digest"], PIN[0])
                self.assertNotIn(PRIVATE, json.dumps(self.observation))
                with self.assertRaises(gate.Failed):
                    gate.model_proof(row)  # The historic default names a different model.

    async def test_invalid_ledger_or_unmatched_durable_call_refuses_proof(self):
        for part, key, value in (
            ("usage", "calls", True), ("usage", "uncertain_calls", False), ("usage", "uncertain_calls", 1),
            ("usage", "output_tokens", 9), ("usage", "total_tokens", 0), ("usage", "cost_usd", False),
            ("usage", "cost_usd", 0.1), ("usage", "pending_calls", 1), ("usage", "reserved_cost_usd", 1),
            ("event", "cost_usd", True), ("event", "input_tokens", 7), ("event", "output_tokens", 0),
            ("event", "output_tokens", 4097), ("event", "model", gate.MODEL), ("event", "provider", "mock"),
            ("event", "simulated", 0), ("event", "node_id", "other"), ("source", "simulated", 0),
            ("run", "id", "e" * 32), ("run", "project", "different"), ("run", "strategy", "repository"),
        ):
            with self.subTest(part=part, key=key, value=value):
                row, events = completed()
                target = {"usage": row["usage"], "event": events[0]["detail"], "run": row,
                          "source": row["result"]["application"]["provenance"][0]}[part]
                target[key] = value
                with self.assertRaises(gate.Failed):
                    await self.submit(row, events)
                self.assertEqual(self.posts, 1)
                self.assertNotIn("confirmed_response_model", self.observation)
                self.assertNotIn(PRIVATE, json.dumps(self.observation))

    async def test_incomplete_duplicate_events_missing_and_over_budget_counts(self):
        for case in ("missing total", "missing call", "missing terminal", "duplicate id", "zero output", "over budget"):
            with self.subTest(case=case):
                row, events = completed()
                if case == "missing total":
                    del row["usage"]["total_tokens"]
                elif case == "missing call":
                    del events[0]
                elif case == "missing terminal":
                    del events[1]
                elif case == "duplicate id":
                    events[1]["id"] = events[0]["id"]
                elif case == "zero output":
                    row["usage"].update(output_tokens=0, total_tokens=6)
                    events[0]["detail"]["output_tokens"] = 0
                else:
                    row["usage"].update(input_tokens=gate.TURN_TOKENS, total_tokens=gate.TURN_TOKENS + 4)
                    events[0]["detail"]["input_tokens"] = gate.TURN_TOKENS
                with self.assertRaises(gate.Failed):
                    await self.submit(row, events)

    async def test_changed_identity_blocks_on_either_side_of_submission(self):
        changed = ("sha256:" + "b" * 64, "installed")
        for pins, posts in (((changed,), 0), ((PIN, changed), 1)):
            with self.subTest(posts=posts), self.assertRaisesRegex(gate.Failed, "local_model_identity_changed"):
                await self.submit(*completed(), pins=pins)
            self.assertEqual(self.posts, posts)
            self.assertIs(self.observation["submitted"], bool(posts))
            self.assertNotIn("confirmed_response_model", self.observation)

    async def test_uncertain_submission_and_cancelled_observer_preserve_only_known_counts(self):
        row, events = completed()
        with self.assertRaisesRegex(gate.Failed, "turn_submission_unconfirmed"):
            await self.submit(row, events, ack={"id": PRIVATE})
        self.assertIsNone(self.observation["submitted"])
        self.assertNotIn(PRIVATE, json.dumps(self.observation))
        with self.assertRaisesRegex(gate.Failed, "turn_observation_timeout"):
            await self.submit(row, events, ack=httpx.ReadTimeout(PRIVATE))
        self.assertIsNone(self.observation["submitted"])
        for terminal_observed in (False, True):
            with self.subTest(terminal_observed=terminal_observed), self.assertRaises(asyncio.CancelledError):
                await self.submit(row if terminal_observed else asyncio.CancelledError(),
                                  asyncio.CancelledError() if terminal_observed else events)
            self.assertIs(self.observation["submitted"], True)
            self.assertEqual(self.observation["accounting"], "recorded" if terminal_observed else "unknown")
            self.assertEqual(self.observation.get("accounted_tokens"), 10 if terminal_observed else None)

    async def test_terminal_failure_reports_charged_uncertainty_and_bounded_error(self):
        row, events = completed()
        row.update(status="failed", result=None)
        row["usage"]["uncertain_calls"] = 1
        events = [{"id": 7, "kind": "run.status", "detail": {"status": "failed"}}]
        for code, reason in ((PRIVATE, "other_run_failure"), ("model_identity_unconfirmed", "model_identity_unconfirmed")):
            row["error"] = {"code": code, "message": PRIVATE}
            with self.subTest(code=reason), self.assertRaisesRegex(gate.Failed, "relay_design_run_failed"):
                await self.submit(row, events)
            self.assertEqual(self.observation["uncertain_calls"], 1)
            self.assertEqual(self.observation["model_replies"], 0)
            self.assertEqual(self.observation["run_error"], reason)
            self.assertNotIn(PRIVATE, json.dumps(self.observation))

    async def test_failed_after_reply_retains_counts_only_for_boolean_flags(self):
        row, events = completed()
        row.update(status="failed", result=None, error={"code": "verification_failed"})
        events[-1]["detail"]["status"] = "failed"
        for flags, counts in (
            ({"usage_estimated": False, "truncated": True}, (0, 1)),
            ({"usage_estimated": False, "truncated": 1}, (None, None)),
        ):
            events[0]["detail"].update(flags)
            with self.subTest(flags=flags), self.assertRaisesRegex(gate.Failed, "relay_design_run_failed"):
                await self.submit(row, events)
            self.assertEqual((self.observation["estimated_replies"], self.observation["truncated_replies"]), counts)
