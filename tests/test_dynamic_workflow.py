import json
import unittest
from dataclasses import replace

from agents import AgentRegistry
from orchestration.dynamic_workflow import (
    DynamicGoalPlan,
    GraphProposal,
    RepairProposal,
    compile_graph,
    revise_graph,
    terminal_checkpoint,
)
from orchestration.goals import Criterion, GoalPlan, build_plan
from orchestration.planning import EngineLimits, InvalidTask
from orchestration.reports import InvalidReport
from strategy_contract import DynamicStrategy, SINGLE_AGENT_STRATEGY


def work(key, objective, **fields):
    return {
        "key": key,
        "objective": objective,
        "role": f"Conservator for {key}",
        "reason": f"Separate contribution for {key}",
        "success": f"Explain the evidence for {key}",
        **fields,
    }


class DynamicWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.registry = AgentRegistry.load()
        self.limits = EngineLimits()
        self.profiles = ("research", "quality_assurance")
        self.criteria = (Criterion("literal-1", "Preserve the inscription M-12."),)
        self.goal = "Summarize condition evidence for manuscript M-12."

    def compile(self, *items, **values):
        proposal = GraphProposal.parse(json.dumps({"rationale": "Preserve distinct observations.", "work": items}))
        options = {
            "goal": self.goal, "criteria": self.criteria, "registry": self.registry, "limits": self.limits,
            "candidates": self.profiles, "worker_cap": 3, "allowance": 3,
        }
        return compile_graph(proposal, **(options | values))

    def test_compiles_fork_and_join_with_novel_roles_on_one_profile(self):
        plan = self.compile(
            work("compare", "Compare observations for conflicts", profile="research", purpose="review",
                 depends_on=["paper", "binding"]),
            work("paper", "Describe fibre deterioration", profile="research", role="Paper fibre historian"),
            work("binding", "Describe wear to fasteners", profile="research", role="Book binding conservator"),
        )
        self.assertEqual([item.assigned_role for item in plan.nodes[:2]],
                         ["Paper fibre historian", "Book binding conservator"])
        self.assertEqual([item.agent for item in plan.nodes], ["research", "research", "research", "manager"])
        self.assertEqual([plan.action(item, {}) for item in plan.nodes], ["run", "run", "wait", "wait"])
        self.assertEqual(plan.nodes[2].dependencies, ("step-1", "step-2"))
        self.assertEqual(plan.nodes[3].dependencies, ("step-1", "step-2", "step-3"))
        self.assertEqual(plan.acceptance_criteria, self.criteria)
        restored = GoalPlan.from_data(plan.as_data(), self.registry, self.limits)
        self.assertIsInstance(restored, DynamicGoalPlan)
        self.assertEqual(restored, plan)

    def test_single_assignment_produces_only_one_answer_node(self):
        plan = self.compile(work("paper", "Identify the fibre binder"), strategy=SINGLE_AGENT_STRATEGY)
        self.assertEqual([(step.id, step.kind) for step in plan.nodes], [("answer", "answer")])
        self.assertEqual(plan.nodes[0].assigned_role, "Conservator for paper")
        self.assertEqual(plan.nodes[0].assignment.max_output_tokens, 384)
        self.assertEqual(plan.action(plan.nodes[0], {}), "run")

    def test_failure_condition_runs_only_when_triggered_with_proven_recovery(self):
        plan = self.compile(
            work("paper", "Assess the fibre", profile="research"),
            work("repair", "Identify fibre with an independent catalogue", purpose="repair",
                 depends_on=["paper"], when={"step": "paper", "outcome": "failure"}),
        )
        root, alternative, final = plan.nodes
        success = {"source": {"text": "Evidence"}}
        done = {root.id: success}
        self.assertEqual(plan.action(alternative, done), "skip")
        self.assertEqual(plan.action(final, done | {alternative.id: terminal_checkpoint("skipped")}), "run")
        done = {root.id: terminal_checkpoint("failed")}
        self.assertEqual(plan.action(alternative, done), "run")
        self.assertEqual(plan.action(final, done | {alternative.id: terminal_checkpoint("failed")}), "blocked")
        self.assertEqual(plan.action(final, done | {alternative.id: success}), "run")

    def test_descendants_of_an_untaken_branch_skip_without_stalling_synthesis(self):
        plan = self.compile(
            work("paper", "Assess the fibre"),
            work("repair", "Use catalogue if the fibre inspection fails", purpose="repair",
                 depends_on=["paper"], when={"step": "paper", "outcome": "failure"}),
            work("notes", "Extract catalogue references", depends_on=["repair"]),
            limits=replace(self.limits, max_depth=3),
        )
        root, repair, notes, final = plan.nodes
        done = {root.id: {"source": {"text": "Fibre evidence"}}}
        self.assertEqual(plan.action(repair, done), "skip")
        done[repair.id] = terminal_checkpoint("skipped")
        self.assertEqual(plan.action(notes, done), "skip")
        self.assertEqual(plan.action(final, done), "wait")
        self.assertEqual(plan.action(final, done | {notes.id: terminal_checkpoint("skipped")}), "run")
        self.assertEqual(plan.action(notes, done | {repair.id: terminal_checkpoint("failed")}), "blocked")

    def test_replan_preserves_completed_work_goals_and_grants(self):
        limits = replace(self.limits, max_depth=3)
        plan = self.compile(
            work("paper", "Describe crystalline evidence", tools=["memory.search"]),
            work("binding", "Assess wear to fasteners"),
            work("review", "Compare conservation priorities", purpose="review",
                 depends_on=["paper", "binding"], when={"step": "paper", "outcome": "success"}),
            limits=limits, goal=f"{self.goal} Use project notes.",
        )
        result = {"source": {"text": "Evidence already recorded."}}
        done = {"step-1": terminal_checkpoint("failed"), "step-2": result}
        repair = RepairProposal.parse('{"objective":"Read the operator\'s supplied fibre notes",'
                                      '"role":"Manuscript catalogue specialist","reason":"Try a separate source",'
                                      '"success":"Identify the fibre with a supporting reference"}')
        revised = revise_graph(plan, repair, failed_id="step-1", checkpoints=done,
                               registry=self.registry, limits=limits)
        self.assertEqual(revised.revision, 1)
        self.assertEqual(revised.acceptance_criteria, plan.acceptance_criteria)
        self.assertEqual(revised.strategy, plan.strategy)
        restored = {node.id: node for node in revised.nodes}
        self.assertEqual(restored["step-1"], plan.nodes[0])
        self.assertEqual(restored["step-2"], plan.nodes[1])
        self.assertEqual(restored["repair-1"].capabilities, ())
        self.assertEqual(restored["repair-1"].agent, plan.nodes[0].agent)
        self.assertEqual(revised.action(restored["repair-1"], done), "run")
        self.assertEqual(revised.action(restored["step-3"], done), "wait")
        self.assertEqual(revised.action(restored["step-3"], done | {"repair-1": result}), "run")
        with self.assertRaisesRegex(InvalidTask, "cannot be revised"):
            revise_graph(revised, repair, failed_id="step-1", checkpoints=done, registry=self.registry, limits=limits)

    def test_repair_cannot_exceed_operator_depth_or_add_recursive_work(self):
        plan = self.compile(
            work("paper", "Assess the fibre"),
            work("review", "Review condition claims", purpose="review", depends_on=["paper"]),
        )
        repair = RepairProposal(objective="Consult catalogue", role="Cataloguer", reason="Recover lost evidence",
                                success="Record the catalogue identifier")
        with self.assertRaisesRegex(InvalidTask, "dependency depth"):
            revise_graph(plan, repair, failed_id="step-1", checkpoints={"step-1": terminal_checkpoint("failed")},
                         registry=self.registry, limits=self.limits)

        for last in (
            work("retry", "Try the external worksheet", purpose="repair", depends_on=["paper"],
                 when={"step": "paper", "outcome": "failure"}),
            work("retry", "Try the inventory", purpose="repair", depends_on=["recover"],
                 when={"step": "recover", "outcome": "failure"}),
        ):
            with self.subTest(last=last), self.assertRaisesRegex(InvalidTask, "one nonrecursive repair"):
                self.compile(
                    work("paper", "Assess the fibre"),
                    work("recover", "Try the catalogue", purpose="repair", depends_on=["paper"],
                         when={"step": "paper", "outcome": "failure"}),
                    last, limits=replace(self.limits, max_depth=3),
                )

    def test_cycle_missing_dependencies_and_duplicate_work_are_rejected(self):
        for items in (
            (work("a", "Read fibre", depends_on=["b"]), work("b", "Assess paper", depends_on=["a"])),
            (work("a", "Read fibre", depends_on=["b"]),),
        ):
            with self.subTest(items=items), self.assertRaisesRegex(InvalidTask, "Cyclic or missing"):
                self.compile(*items)
        with self.assertRaisesRegex(InvalidTask, "Duplicate workflow work"):
            self.compile(work("a", "Assess fibre."), work("b", "ASSESS  FIBRE"))

    def test_proposal_cannot_change_runtime_permissions_or_success(self):
        for fields in (
            {"code": "unregistered operation"},
            {"delegates": ["other"]},
            {"max_output_tokens": 900},
            {"tools": ["system.execute"]},
        ):
            with self.subTest(fields=fields), self.assertRaises(InvalidReport):
                self.compile(work("paper", "Assess fibre", **fields))
        for fields in ({"profile": "manager"}, {"tools": ["memory.search"]}):
            with self.subTest(fields=fields), self.assertRaisesRegex(InvalidTask, "unavailable profile or tool"):
                self.compile(work("paper", "Assess fibre", **fields))
        with self.assertRaises(InvalidReport):
            GraphProposal.parse(json.dumps({"rationale": "Change acceptance", "work": [work("paper", "Assess fibre")],
                                           "acceptance_criteria": []}))
        for fields in ({"reason": " "}, {"success": " "}, {"role": "Hidden\nremit"}):
            with self.subTest(fields=fields), self.assertRaisesRegex(InvalidTask, "agent (assignment|remit)"):
                self.compile(work("paper", "Assess fibre", **fields))

    def test_hardware_allowance_and_operator_strength_limit_agent_count(self):
        items = (work("paper", "Assess fibre"), work("binding", "Assess binding"))
        for setting in ({"worker_cap": 1}, {"allowance": 1}, {"candidates": ()},
                        {"strategy": DynamicStrategy(max_agents=1)}):
            with self.subTest(setting=setting), self.assertRaisesRegex(InvalidTask, "available resources"):
                self.compile(*items, **setting)
        with self.assertRaisesRegex(InvalidTask, "delegation limit"):
            self.compile(*items, strength="weak")

    def test_review_ablation_does_not_remove_acceptance_criteria(self):
        first = work("paper", "Assess fibre")
        second = work("check", "Check those claims", purpose="review", depends_on=["paper"])
        strategy = DynamicStrategy(independent_review=False)
        with self.assertRaisesRegex(InvalidTask, "independent review"):
            self.compile(first, second, strategy=strategy)
        self.assertEqual(self.compile(first, strategy=strategy).acceptance_criteria, self.criteria)

    def test_legacy_plan_round_trips_and_cannot_claim_dynamic_mode(self):
        plan = build_plan(self.goal, "direct", "direct", None, self.registry, self.limits, [], 0)
        self.assertEqual(GoalPlan.from_data(plan.as_data(), self.registry, self.limits), plan)
        with self.assertRaisesRegex(InvalidTask, "unsupported goal plan"):
            GoalPlan.from_data(plan.as_data() | {"mode": "dynamic"}, self.registry, self.limits)
