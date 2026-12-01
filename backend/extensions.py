"""Describe the contracts implemented by this reviewed host installation."""

from agents import PROFILE_VERSION
from automation.actions import ACTIONS
from integrations.recipes import RECIPE_PAYLOAD_VERSION
from integrations.sdk import SDK_VERSION
from models.routing import MODEL_CATALOG_VERSION
from orchestration.goals import MODES, PLAN_VERSION


def extension_catalog(tools, *, engineering=False, strategies=None, providers=()):
    if strategies is None:
        strategies = ("engineering", "repository") if engineering else ()
    catalog = {
        "version": 1,
        "skills": {"schema_version": 1, "scope": ["project", "global"], "endpoint": "/api/projects/{project}/skills"},
        "automations": {"version": 1, "scope": "reviewed_project_workflows", "actions": list(ACTIONS)},
        "integration_sdk": {"version": SDK_VERSION, "scope": "approved_project_actions", "providers": list(providers)},
        "agent_profiles": {"version": PROFILE_VERSION, "source": "host_manifest"},
        "tools": tools.describe(),
        "local_model_catalog": {"version": MODEL_CATALOG_VERSION, "source": "host_manifest"},
        "model_adapters": [
            {"id": "mock", "version": 1, "scope": "simulated"},
            {"id": "local", "version": 1, "scope": "private_openai_compatible"},
            {"id": "external", "version": 1, "scope": "owner_approved_handoff"},
        ],
        "integrations": [{"id": "project_recipes", "version": RECIPE_PAYLOAD_VERSION, "scope": "owner_scheduled"}],
        "execution_strategies": [
            {"id": "task_graph", "version": 1, "endpoint": "/api/tasks"},
            {"id": "conversation_plan", "version": PLAN_VERSION, "endpoint": "/api/projects/{project}/conversations",
             "modes": list(MODES)},
        ],
    }
    for strategy, scope in (("engineering", "local_broker"), ("repository", "managed_python_project"),
                            ("application", "managed_data_application")):
        if strategy in strategies:
            catalog["execution_strategies"].append({"id": strategy, "version": 1, "scope": scope})
    return catalog
