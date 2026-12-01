import unittest

from agents import AgentRegistry
from models import Gateway, RunBudget
from orchestration.adaptive import AdaptiveRun
from orchestration.engineering import EngineeringRun
from orchestration.goals import GoalPlan
from orchestration.planning import EngineLimits, InvalidTask


class ExecutionStrengthTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.registry = AgentRegistry.load()
        self.limits = EngineLimits(max_depth=4, max_workers=4)
        self.runner = AdaptiveRun(self.registry, Gateway.from_env({"MODEL_PROVIDER": "mock"}), None, self.limits)

    async def prepare(self, goal, mode, strength):
        return await self.runner.prepare(goal, [], mode, RunBudget(), lambda *_: None, strength=strength)

    async def test_four_domains_obey_tier_and_keep_remaining_work(self):
        tasks = ["Review the code", "Analyze the dataset", "Inspect server deployment", "Audit privacy"]
        goal = "Tasks:\n" + "\n".join(f"- {task}" for task in tasks)
        for strength, count in (("weak", 1), ("medium", 2), ("deep", 3), ("strong", 4)):
            with self.subTest(strength=strength):
                plan = await self.prepare(goal, "auto", strength)
                workers = [step for step in plan.nodes if step.agent != "manager"]
                self.assertEqual(len(workers), count)
                self.assertTrue(all(task in " ".join(step.objective for step in workers) for task in tasks))
                if count == 4:
                    self.assertEqual([step.agent for step in workers],
                                     ["software_engineer", "data_analyst", "devops", "security_reviewer"])
                    with self.assertRaisesRegex(InvalidTask, "strength"):
                        GoalPlan.from_data(plan.as_data(), self.registry, self.limits, strength="weak")
                    self.assertEqual(GoalPlan.from_data(plan.as_data(), self.registry, self.limits), plan)

    async def test_auto_chains_a_list_using_an_earlier_result_and_hebrew_stages(self):
        for goal in ("Tasks:\n- Design the software\n- Verify the draft",
                     "תחילה נתח את הנתונים, ולבסוף סקור את הקוד"):
            with self.subTest(goal=goal):
                plan = await self.prepare(goal, "auto", "medium")
                self.assertEqual(plan.mode, "workflow")
                self.assertEqual(plan.nodes[1].dependencies, ("step-1",))

    async def test_manual_workflows_and_fallback_follow_the_current_domain(self):
        for goal, roles in (("בנה את הקוד ואז נתח את הנתונים", ["software_engineer", "data_analyst"]),
                            ("Review the server then audit privacy", ["devops", "security_reviewer"])):
            with self.subTest(goal=goal):
                plan = await self.prepare(goal, "workflow", "medium")
                self.assertEqual([step.agent for step in plan.nodes[:-1]], roles)
                self.assertEqual(plan.nodes[1].dependencies, ("step-1",))
                self.assertNotEqual(plan.nodes[0].objective, plan.nodes[1].objective)

        plans = [await self.prepare(goal, "multi_agent", "medium")
                 for goal in ("Docker deployment and server privacy", "Code quality and software tests")]
        self.assertEqual([p.nodes[0].agent for p in plans], ["devops", "software_engineer"])
        self.assertEqual([p.nodes[1].agent for p in plans], ["security_reviewer", "quality_assurance"])
        self.assertIn("Docker deployment", plans[0].nodes[0].objective)

    async def test_simple_request_stays_direct_at_every_strength(self):
        for strength in ("instant", "weak", "medium", "deep", "strong"):
            plan = await self.prepare("What is a dataset?", "auto", strength)
            self.assertEqual([step.agent for step in plan.nodes], ["manager"])
        with self.assertRaises(InvalidTask):
            await self.prepare("Review the code", "auto", "extreme")

    async def test_weak_engineering_keeps_all_broker_gates_with_one_specialist(self):
        runner = EngineeringRun(None, None, self.registry)
        legacy = await runner.prepare("Build a form", [], "engineering", None, None)
        self.assertEqual(runner.parse_plan(legacy.as_data()).as_data(), legacy.as_data())
        weak = await runner.prepare("Build a form", [], "engineering", None, None, strength="weak")
        self.assertEqual({node.agent for node in weak.nodes}, {"software_engineer"})
        self.assertEqual([node.capabilities for node in weak.nodes], [node.capabilities for node in legacy.nodes])
        self.assertEqual(runner.parse_plan(weak.as_data(), strength="weak").as_data(), weak.as_data())
        tampered = weak.as_data()
        tampered["nodes"][2]["agent"] = "quality_assurance"
        with self.assertRaises(InvalidTask):
            runner.parse_plan(tampered, strength="weak")
