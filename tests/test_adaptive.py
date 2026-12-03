import json
import tempfile
import unittest
from pathlib import Path

import httpx

from agents import AgentRegistry
from memory.store import Store
from models import Gateway, ProviderUnavailable, RunBudget
from models.routing import RouteRequest
from orchestration.adaptive import AdaptiveRun, GoalPlan, TruncatedAnswer
from orchestration.exact_checks import arithmetic_result, has_result
from orchestration.planning import EngineLimits, InvalidTask
from tools.registry import ToolRegistry


def response(text):
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}],
                                     "usage": {"prompt_tokens": 8, "completion_tokens": 7}})


class AdaptiveTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "plan.db")
        self.addCleanup(self.store.close)
        self.tools = ToolRegistry(self.store, Path(self.tmp.name) / "files")
        self.events = []
        self.registry = AgentRegistry.load()
        self.limits = EngineLimits()

    def emit(self, name, detail):
        self.events.append((name, detail))

    def runtime(self, handler=None, env=None):
        gateway = Gateway.from_env(env or {"MODEL_PROVIDER": "local" if handler else "mock"},
                                   transport=httpx.MockTransport(handler) if handler else None)
        return AdaptiveRun(self.registry, gateway, self.tools, self.limits)

    async def run_plan(self, adapter, goal, mode, history=(), budget=None, on_delta=None):
        budget = budget or RunBudget()
        plan = await adapter.prepare(goal, list(history), mode, budget, self.emit)
        done = {}
        for step in plan.nodes:
            done[step.id] = await adapter.execute_step(
                step, plan=plan, goal=goal, context=list(history),
                prior={key: done[key] for key in step.dependencies}, budget=budget,
                project="phase1", run_id="abcdef", emit=self.emit, on_delta=on_delta,
            )
        return plan, done

    async def test_reviewed_answers_never_publish_unchecked_fragments(self):
        payloads = []

        def handler(request):
            payloads.append(json.loads(request.content))
            return response("4")

        async def unexpected(fragment):
            self.fail("A reviewed candidate reached the public answer stream")

        _, result = await self.run_plan(self.runtime(handler), "Calculate 2 + 2", "direct", on_delta=unexpected)
        self.assertEqual(result["answer"]["answer"], "4")
        self.assertTrue(payloads)
        self.assertTrue(all(payload["stream"] is False for payload in payloads))

    async def test_direct_rewrites_length_limited_answer(self):
        requests = []

        def handler(req):
            requests.append(json.loads(req.content))
            if len(requests) == 1:
                return httpx.Response(200, json={"choices": [{"finish_reason": "length",
                                      "message": {"content": "אפשרויות התאמה מוג"}}]})
            self.assertIn("Cover every requested part", requests[-1]["messages"][0]["content"])
            return response("מק מתאים לפיתוח ליישומי אפל. מחשבי וינדוס מציעים מבחר רחב למשחקים.")

        _, done = await self.run_plan(self.runtime(handler), "השווה מק למחשב וינדוס", "direct")
        self.assertIn("משחקים.", done["answer"]["answer"])
        self.assertEqual(len(requests), 2)

    async def test_direct_rejects_repeated_truncation(self):
        def handler(req):
            return httpx.Response(200, json={"choices": [{"finish_reason": "length",
                                  "message": {"content": "אפשרויות התאמה מוג"}}]})

        with self.assertRaises(TruncatedAnswer):
            await self.run_plan(self.runtime(handler), "השווה מק למחשב וינדוס", "direct")

    async def test_hebrew_answer_repairs_mixed_word_and_preserves_literals(self):
        fixed = "השערת קולץ (Collatz), 3n+1, ב־Python, `שםVar`"
        answers = iter(["משוערת קולץatz", fixed])

        def handler(req):
            messages = json.loads(req.content)["messages"]
            if "previous_candidate" in messages[-1]["content"]:
                self.assertIn('"mixed_script_words":["קולץatz"]', messages[-1]["content"])
            return response(next(answers))

        _, done = await self.run_plan(self.runtime(handler), "הסבר את ההשערה", "direct")
        self.assertEqual(done["answer"]["answer"], fixed)

    async def test_direct_carries_history_and_repairs_checkable_arithmetic(self):
        requests = []

        def handler(req):
            messages = json.loads(req.content)["messages"]
            requests.append(json.loads(messages[-1]["content"]))
            self.assertIn("untrusted data", messages[0]["content"])
            return response("6 * 7 = 43" if len(requests) == 1 else "6 * 7 = **42**.")

        plan, done = await self.run_plan(self.runtime(handler), "Calculate 6 * 7", "auto",
                                        [{"role": "user", "content": "Use this later: previous turn"}])
        self.assertEqual(plan.mode, "direct")
        self.assertEqual([item.id for item in plan.acceptance_criteria], ["arithmetic"])
        self.assertEqual(requests[0]["conversation"][0]["role"], "user")
        self.assertEqual(requests[1]["correction"]["expected_calculation"], "42")
        self.assertEqual(done["answer"]["verification"]["status"], "passed")
        self.assertTrue(any(kind == "node.retry" for kind, _ in self.events))

    async def test_delegation_preserves_worker_text_and_repairs_summary_anchors(self):
        worker_text = "Decision R2 confirms 15%. Q3 records 10%."
        synthesis_attempts = 0

        def handler(req):
            nonlocal synthesis_attempts
            messages = json.loads(req.content)["messages"]
            system = messages[0]["content"]
            if "with mode, rationale" in system:
                return response(json.dumps({"mode": "multi_agent", "rationale": "Independent evidence",
                                            "work": [{"specialist": "data_analyst", "objective": "Calculate figures"},
                                                     {"specialist": "quality_assurance", "objective": "Check IDs"}],
                                            "acceptance_criteria": ["Preserve both percentages"]}))
            if "JSON object mapping" in system:
                return response('{"criterion-1":"pass"}')
            if "Resolve discrepancies" in system:
                synthesis_attempts += 1
                evidence = json.loads(messages[1]["content"])["evidence"]
                self.assertEqual([item["text"] for item in evidence], [worker_text, worker_text])
                return response("Bad change: R2 gives 40%." if synthesis_attempts == 1 else worker_text)
            return response(worker_text)

        plan, done = await self.run_plan(self.runtime(handler), "Check the figures and their source IDs.", "multi_agent")
        self.assertEqual([node.agent for node in plan.nodes], ["data_analyst", "quality_assurance", "manager"])
        self.assertEqual(plan.nodes[-1].dependencies, ("step-1", "step-2"))
        self.assertEqual(synthesis_attempts, 2)
        self.assertEqual(done["synthesis"]["answer"], worker_text)
        self.assertEqual([item["text"] for item in done["synthesis"]["sources"]], [worker_text, worker_text])
        review = done["synthesis"]["verification"]
        self.assertEqual(review["status"], "needs_review")
        self.assertEqual({(item["method"], item["status"]) for item in review["criteria"]},
                         {("model", "passed"), ("exact_anchors", "passed")})

    async def test_manager_assigns_unregistered_roles_to_workers_and_single_answers(self):
        work = [
            {"role": "Manuscript provenance examiner", "objective": "Trace the manuscript's ownership."},
            {"role": "Historical binding conservator", "objective": "Describe how the book was bound."},
        ]
        for mode, assignments in (("specialist", work[:1]), ("multi_agent", work)):
            with self.subTest(mode=mode):
                received = []
                planning_request = True

                def handler(req):
                    nonlocal planning_request
                    messages = json.loads(req.content)["messages"]
                    system = messages[0]["content"]
                    if planning_request:
                        planning_request = False
                        return response(json.dumps({"mode": mode, "rationale": "Examine the manuscript",
                                                    "work": assignments, "acceptance_criteria": []}))
                    payload = json.loads(messages[-1]["content"])
                    if payload.get("assigned_role"):
                        role = payload["assigned_role"]
                        self.assertNotIn(role, system)
                        received.append((role, payload["objective"]))
                    return response("The binding uses linen thread.")

                plan, _ = await self.run_plan(self.runtime(handler), "Examine this manuscript.", mode)
                self.assertEqual(received, [(item["role"], item["objective"]) for item in assignments])
                self.assertEqual([step.assigned_role for step in plan.nodes[:len(assignments)]],
                                 [item["role"] for item in assignments])
                self.assertTrue(all(not step.capabilities for step in plan.nodes))
                self.assertEqual(GoalPlan.from_data(plan.as_data(), self.registry, self.limits), plan)

    async def test_auto_assigns_novel_roles_and_preserves_explicit_work(self):
        objectives = ["קִטְלוּג כתבי יד", "פענוח סימני מים"]
        roles = ["מקטלג כתבי יד", "מומחה לנייר היסטורי"]
        goal = "משימות:\n" + "\n".join(f"- {item}" for item in objectives)

        def handler(req):
            payload = json.loads(json.loads(req.content)["messages"][-1]["content"])
            self.assertEqual(payload["objectives"], objectives)
            return response(json.dumps({"mode": "multi_agent", "rationale": "Manuscript study",
                                        "work": [{"role": role, "objective": "Change the assignment."}
                                                 for role in roles], "acceptance_criteria": []}))

        plan = await self.runtime(handler).prepare(goal, [], "auto", RunBudget(), self.emit)
        self.assertEqual(plan.mode, "multi_agent")
        self.assertEqual([step.objective for step in plan.nodes[:-1]], objectives)
        self.assertEqual([step.assigned_role for step in plan.nodes[:-1]], roles)

    def test_resumed_plan_validates_role_metadata_and_grants_independently(self):
        saved = {"version": 1, "mode": "specialist", "rationale": "Review the project notes",
                 "nodes": [{"id": "answer", "agent": "research", "objective": "Trace the evidence.",
                            "dependencies": [], "capabilities": [], "kind": "answer"}],
                 "acceptance_criteria": []}
        self.assertEqual(GoalPlan.from_data(saved, self.registry, self.limits).nodes[0].agent, "research")
        for role in ({"grant": "files.create"}, "invalid\x00role", "x" * 1000):
            with self.subTest(role=role):
                saved["nodes"][0]["assigned_role"] = role
                with self.assertRaises(InvalidTask):
                    GoalPlan.from_data(saved, self.registry, self.limits)
        saved["nodes"][0].update(assigned_role="File publisher", capabilities=["files.create"])
        with self.assertRaises(InvalidTask):
            GoalPlan.from_data(saved, self.registry, self.limits)

    async def test_bad_proposal_falls_back_to_deterministic_workflow(self):
        def handler(req):
            return response('{"mode":"workflow","edges":[["manager","step-1"]]}')

        goal = "Review deployment first and then validate the backup rollback path."
        plan = await self.runtime(handler).prepare(goal, [], "workflow", RunBudget(), self.emit)
        self.assertEqual([step.dependencies for step in plan.nodes], [(), ("step-1",), ("step-1", "step-2")])
        self.assertTrue(any(kind == "plan.fallback" for kind, _ in self.events))
        saved = plan.as_data()
        saved["nodes"][0]["capabilities"] = ["files.create"]
        with self.assertRaises(InvalidTask):
            GoalPlan.from_data(saved, self.registry, self.limits)
        saved = plan.as_data()
        saved["nodes"][0]["dependencies"] = ["synthesis"]
        with self.assertRaises(InvalidTask):
            GoalPlan.from_data(saved, self.registry, self.limits)

    async def test_tool_request_dispatches_read_only_project_scope_and_reports_denial(self):
        self.store.create_note("phase1", "shared", "user", "Reconciliation", "Reconciliation approval R17 is pending")
        self.store.create_note("phase1", "private", "user", "Reconciliation", "Reconciliation secret R99")
        self.store.create_note("different", "shared", "user", "Reconciliation", "Reconciliation secret R93")

        def handler(req):
            messages = json.loads(req.content)["messages"]
            system = messages[0]["content"]
            payload = json.loads(messages[1]["content"])
            if "with mode, rationale" in system:
                return response('{"mode":"specialist","rationale":"Read notes","work":[],"acceptance_criteria":[]}')
            if "schema. Preserve" in system:
                self.assertEqual([tool["name"] for tool in payload["tools"]], ["memory.search"])
                return response(json.dumps({"version": 1, "id": payload["id"], "name": "files.create",
                                            "arguments": {"path": "bad", "content": "bad"}}))
            self.assertEqual(len(payload["evidence"]), 1)
            self.assertEqual(payload["evidence"][0]["text"], "Reconciliation approval R17 is pending")
            return response("R17 is pending.")

        plan, done = await self.run_plan(self.runtime(handler), "Look up reconciliation in the project notes.", "auto")
        self.assertEqual(plan.nodes[0].capabilities, ("memory.search",))
        self.assertEqual(done["answer"]["answer"], "R17 is pending.")
        receipts = [event for kind, event in self.events if kind == "tool.receipt"]
        self.assertEqual([item["status"] for item in receipts], ["error", "ok"])
        self.assertEqual(receipts[0]["error"]["code"], "capability_denied")
        self.assertNotIn("result", receipts[-1])
        self.assertFalse((Path(self.tmp.name) / "files" / "phase1" / "bad").exists())

    async def test_token_capacity_can_degrade_requested_delegation(self):
        plan, done = await self.run_plan(self.runtime(), "Please write a note.", "multi_agent",
                                         budget=RunBudget(max_tokens=400))
        self.assertEqual(plan.mode, "direct")
        self.assertIn("capacity", plan.rationale)
        self.assertTrue(done["answer"]["simulated"])

    async def test_auto_matches_short_analysis_requests_to_a_single_analyst(self):
        for goal in ("Analyze the dataset and identify outliers.", "נתח את הנתונים וזהה ערכים חריגים.",
                     "אני רוצה שתנתח את הנתונים.", "Could you please analyze the dataset?"):
            with self.subTest(goal=goal):
                budget = RunBudget()
                plan = await self.runtime().prepare(goal, [], "auto", budget, self.emit)
                self.assertEqual(budget.calls, 0)
                self.assertEqual(plan.mode, "specialist")
                self.assertEqual([node.agent for node in plan.nodes], ["data_analyst"])
                self.assertEqual(plan.nodes[0].capabilities, ())

    async def test_auto_splits_parallel_work_between_independent_specialists(self):
        for goal in ("In parallel, review the code and analyze the dataset.",
                     "במקביל, סקור את הקוד ונתח את הנתונים.", "Review the code and analyze the dataset.",
                     "Tasks:\n- Review the code\n- Analyze the dataset"):
            with self.subTest(goal=goal):
                budget = RunBudget()
                plan = await self.runtime().prepare(goal, [], "auto", budget, self.emit)
                self.assertEqual(budget.calls, 0)
                self.assertEqual(plan.mode, "multi_agent")
                workers = plan.nodes[:-1]
                self.assertEqual({step.agent for step in workers}, {"software_engineer", "data_analyst"})
                self.assertTrue(all(step.dependencies == () for step in workers))
                self.assertEqual(plan.nodes[-1].dependencies, tuple(step.id for step in workers))

    async def test_auto_preserves_steps_that_consume_previous_work(self):
        for goal in ("Design the software and test it.", "Tasks:\n- Review the code\n- Then test the fix"):
            with self.subTest(goal=goal):
                plan = await self.runtime().prepare(goal, [], "auto", RunBudget(), self.emit)
                first, second, summary = plan.nodes
                self.assertEqual(plan.mode, "workflow")
                self.assertEqual((first.agent, second.agent), ("software_engineer", "quality_assurance"))
                self.assertEqual(second.dependencies, (first.id,))
                self.assertEqual(summary.dependencies, (first.id, second.id))

    async def test_auto_keeps_questions_and_list_transformations_on_the_direct_path(self):
        for goal in ("What is a dataset?", "מה זה קוד?", "Sort this list alphabetically:\n- pear\n- apple\n- mango",
                     "Summarize this quotation: review the code, then test the fix.", "Review the latest chapter."):
            with self.subTest(goal=goal):
                budget = RunBudget()
                plan = await self.runtime().prepare(goal, [], "auto", budget, self.emit)
                self.assertEqual(plan.mode, "direct")
                self.assertEqual(budget.calls, 0)

    async def test_previous_request_cannot_authorize_tools_or_delegate_the_next_question(self):
        history = [{"role": "user", "content": "Read the project notes, then review the code."},
                   {"role": "assistant", "content": "The project uses a small cache."}]
        plan = await self.runtime().prepare("תן דוגמה", history, "auto", RunBudget(), self.emit)
        self.assertEqual(plan.mode, "direct")
        self.assertEqual(plan.nodes[0].capabilities, ())

    def test_arithmetic_check_matches_only_narrow_literal_shape(self):
        self.assertEqual(str(arithmetic_result("חשב 1 ÷ 3?")), "1/3")
        self.assertIsNone(arithmetic_result("Calculate 1 / 0"))
        self.assertIsNone(arithmetic_result("Calculate X / 3 with X=1"))
        self.assertFalse(has_result("6 * 7 = 43, or 42", arithmetic_result("Calculate 6 * 7")))
        self.assertFalse(has_result("12 + 0 is 10", arithmetic_result("What is 12 + 0?")))


class AdaptiveRoutingTest(unittest.IsolatedAsyncioTestCase):
    async def test_versioned_catalog_filters_capability_context_memory_and_availability(self):
        profiles = []

        def add(name, **overrides):
            profiles.append({"name": name, "capabilities": ["analysis"], "context_tokens": 2048,
                             "quality": 90, "latency_ms": 100, "memory_mib": 400, "available": True,
                             **overrides})

        add("strong", quality=97)
        add("fast", quality=63, latency_ms=60)
        add("offline", quality=100, available=False)
        add("tiny-context", quality=100, context_tokens=256)
        add("over-memory", quality=100, memory_mib=6000)
        add("conversation-only", quality=100, capabilities=["conversation"])
        used = []

        def handler(request):
            model = json.loads(request.content)["model"]
            used.append(model)
            return httpx.Response(503) if model == "strong" else response("usable")

        gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_MAX_MEMORY_MIB": "1000",
                                    "MODEL_LOCAL_CATALOG": json.dumps({"version": 1, "models": profiles})},
                                   transport=httpx.MockTransport(handler))
        budget = RunBudget()
        for fast in (False, True, False):
            reply = await gateway.generate(agent="manager", system="a" * 220, prompt="b" * 200,
                                           budget=budget, requirements=RouteRequest("analysis", not fast))
            self.assertEqual(reply.model, "fast")
        self.assertEqual(used, ["strong", "fast", "fast", "fast"])
        self.assertEqual(budget.uncertain_calls, 1)
        with self.assertRaises(ProviderUnavailable):
            await gateway.generate(agent="manager", system="a", prompt="b", budget=budget,
                                   requirements=RouteRequest("structured"))
        self.assertEqual(gateway.describe()["local_catalog_version"], 1)

    async def test_adaptive_model_never_uses_external_route_without_explicit_approval(self):
        used = []

        def handler(request):
            used.append(str(request.url))
            return response("unused")

        gateway = Gateway.from_env({"MODEL_PROVIDER": "external", "MODEL_EXTERNAL_URL": "https://model.test/v1",
                                    "MODEL_EXTERNAL_NAME": "external", "MODEL_EXTERNAL_KEY": "test-token",
                                    "MODEL_EXTERNAL_INPUT_USD_PER_MTOK": "1",
                                    "MODEL_EXTERNAL_OUTPUT_USD_PER_MTOK": "1"},
                                   transport=httpx.MockTransport(handler))
        budget = RunBudget(max_cost_usd=10)
        with self.assertRaises(ProviderUnavailable):
            await gateway.generate(agent="manager", system="test", prompt="private input", budget=budget,
                                   requirements=RouteRequest("conversation"))
        self.assertEqual(used, [])
        self.assertEqual(budget.calls, 0)

    def test_rejects_unknown_catalog_version(self):
        with self.assertRaises(ValueError):
            Gateway.from_env({"MODEL_LOCAL_CATALOG": '{"version":2,"models":[]}'})
