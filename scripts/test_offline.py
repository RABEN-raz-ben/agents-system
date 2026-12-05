"""Run one reproducible unittest lane from the repository checkout."""

import argparse
import os
from pathlib import Path
import re
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
# A class or method can override its module when existing files cover multiple lanes.
# Use names relative to the tests package, matching unittest's case IDs.
SELECTORS = {
    "unit": {
        "test_push_commits", "test_strategy_evolution.StrategyContractTests",
        "test_cluster_worker", "test_learning_worker", "test_personal_learning_worker", "test_local_learning_launcher.LauncherTests",
        "test_cluster_learning.LearningProtocolTests",
        "test_learning_cohorts", "test_learning_artifacts.RepairTests", "test_case_proposals.ProposalControlTests",
        "test_runtime_policy.RuntimeEligibilityTests", "test_adaptive_learning.AdaptivePlanTests",
        "test_cluster_peer", "test_compose_local", "test_cluster_shared.SharedProjectionTests",
        "test_cluster_postgres.ClusterConfigTests",
        "test_dynamic_workflow", "test_dynamic_families", "test_dynamic_system_cases", "test_dynamic_evaluation.GeneratorTests",
        "test_dynamic_evaluation.GradeTests", "test_dynamic_artifacts",
        "test_research_evidence",
        "test_web_intent", "test_sports_research", "test_research_links",
        "test_bilingual_memory",
        "test_cloud_policy", "test_hardware_resources",
        "test_automation_triggers",
        "test_engine.ProfileTest",
        "test_execution_delivery.BrowserProtocolTests",
        "test_lab_evaluation.DatasetTests",
        "test_lab_proposals.FailureAnalysisTests",
        "test_memory_retrieval.EmbeddingSettingsTests",
        "test_offline_suites",
        "test_development_lock", "test_development_profiles",
        "test_repository_edits", "test_repository_agent",
        "test_repository_workflow.IndependentInvoiceGradeTests",
        "test_validation_evidence", "test_acceptance_profile",
    },
    "integration": {
        "test_research_workflow",
        "test_cluster_api", "test_cluster_postgres", "test_cluster_learning", "test_cluster_shared", "test_cluster_process", "test_cluster_join_process",
        "test_cluster_membership", "test_control_identity", "test_control_plane",
        "test_adaptive_learning", "test_runtime_policy", "test_case_proposals",
        "test_local_learning_launcher.BootstrapTests", "test_learning_artifacts.RepairQueueTests",
        "test_dynamic_conversation", "test_strategy_evolution.StrategyExperimentTests",
        "test_dynamic_evaluation", "test_dynamic_live",
        "test_commit_checks",
        "test_research_privacy",
        "test_chat_research", "test_research_traversal",
        "test_capability_workflows", "test_memory_patterns", "test_skill_acceptance", "test_skills",
        "test_app_package", "test_app_runtime", "test_managed_model_proof", "test_app_schema", "test_app_server",
        "test_application_approvals", "test_application_workflow", "test_managed_acceptance",
        "test_execution_strength", "test_adaptive", "test_api", "test_archive", "test_automation_state",
        "test_automation_webhooks", "test_automations_api", "test_benchmark",
        "test_broker_admission", "test_compose_state", "test_conversation_runs",
        "test_engine", "test_engineering", "test_evaluate", "test_execution_delivery",
        "test_execution_sandbox", "test_execution_workspace", "test_extensions",
        "test_external", "test_history", "test_ingress", "test_integration_providers",
        "test_integrations", "test_lab_evaluation", "test_lab_handoff",
        "test_lab_maintenance", "test_lab_proposals", "test_lab_release",
        "test_lab_general", "test_lab_config_release", "test_lab_config_experiments", "test_lab_engineering",
        "test_lab_research_assessment", "test_lab_observations", "test_lab_model_policy", "test_lab_lessons",
        "test_lab_reviews", "test_lab_workspace", "test_mcp", "test_memory",
        "test_memory_ingestion", "test_memory_retrieval", "test_model_admin",
        "test_models", "test_model_stream", "test_adaptive_gateway", "test_project_memory", "test_recipes", "test_server_host",
        "test_development_cache", "test_development_sandbox", "test_development_acceptance",
        "test_development_environment", "test_repository_agent.DevelopmentApprovalResumeTests",
        "test_repository_workflow", "test_repository_checks", "test_repository_adoption",
        "test_setup", "test_tools", "test_validation_inputs",
        "test_system_archive", "test_website_acceptance",
    },
    "container": {
        "test_lab_workspace.WorkspaceTests.test_actual_isolated_retrieval",
        "test_memory_ingestion.OCIParserAcceptance",
        "test_learning_artifacts.IsolatedRepairTests",
        "test_dynamic_artifacts.DynamicArtifactTests.test_real_loopback_observer_and_candidate_uid",
        "test_dynamic_artifacts.DynamicArtifactTests.test_real_app_browser_and_persistence",
        "test_dynamic_artifacts.DynamicArtifactTests.test_real_isolated_repair_rejects_unfixed_starter",
    },
    "cluster-model": {"test_cluster_process.ClusterProcessTests.test_control_plane_with_one_installed_model"},
}


def cases(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from cases(item)
        else:
            yield item


def partition(suite, selectors):
    by_selector = {}
    lanes = {name: unittest.TestSuite() for name in selectors}
    for lane, names in selectors.items():
        for name in names:
            if name in by_selector:
                raise ValueError(f"Duplicate lane assignment for {name}")
            by_selector[name] = lane
    seen = set()
    used = set()
    for case in cases(suite):
        name = case.id().removeprefix("tests.")
        if name in seen:
            raise ValueError(f"Duplicate discovered test {name}")
        seen.add(name)
        selector = name
        while selector and selector not in by_selector:
            selector = selector.rpartition(".")[0]
        if not selector:
            raise ValueError(f"Unclassified test {name}")
        used.add(selector)
        lanes[by_selector[selector]].addTest(case)
    stale = by_selector.keys() - used
    if stale:
        raise ValueError("Selectors matched no tests: " + ", ".join(sorted(stale)))
    if any(lane.countTestCases() == 0 for lane in lanes.values()):
        raise ValueError("An empty test lane cannot pass")
    return lanes


def discover_lanes():
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    if loader.errors:
        raise ValueError("\n".join(loader.errors))
    # unittest silently ignores unpackaged subdirectories and modules with no cases.
    modules = {case.__class__.__module__ for case in cases(suite)}
    for path in sorted((ROOT / "tests").rglob("test*.py")):
        if ".".join(path.relative_to(ROOT).with_suffix("").parts) not in modules:
            raise ValueError(f"No unittest cases discovered in {path.relative_to(ROOT)}")
    return partition(suite, SELECTORS)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lane", choices=["unit", "integration", "all", "container", "cluster-model"],
                        help="all runs both offline lanes; container requires two pinned local image IDs")
    parser.add_argument("--with-postgres", action="store_true",
                        help="Run integration against a freshly initialized local PostgreSQL")
    args = parser.parse_args(argv)
    if args.with_postgres:
        if args.lane not in {"all", "integration"}:
            parser.error("--with-postgres requires integration or all")
        from scripts.cluster_test_database import main as run_with_postgres
        return run_with_postgres([sys.executable, "-m", "scripts.test_offline", args.lane])
    if args.lane == "container":
        for variable in ("RELAY_LAB_TEST_IMAGE", "RELAY_TEST_PARSER_IMAGE", "RELAY_DYNAMIC_TEST_IMAGE"):
            if not re.fullmatch(r"sha256:[0-9a-f]{64}", os.environ.get(variable, "")):
                parser.exit(2, f"Set {variable} to the full SHA-256 ID of an installed image.\n")
    try:
        lanes = discover_lanes()
    except ValueError as error:
        parser.exit(2, f"{error}\n")
    names = ("unit", "integration") if args.lane == "all" else (args.lane,)
    suite = unittest.TestSuite(lanes[name] for name in names)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() and not result.skipped else 1


if __name__ == "__main__":
    sys.exit(main())
