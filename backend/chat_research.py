"""Start a bounded project web check for an ordinary chat turn."""

from integrations.net import host_of
from integrations.sdk import IntegrationError
from orchestration.web_intent import public_source_urls


def _can_check(profile, hosts):
    if profile["kind"] != "web" or not profile["enabled"]:
        return False
    config = profile["config"]
    if hosts:
        return config.get("discover_sources", False) or hosts.issubset(config["allowed_hosts"])
    if config["search_provider"] == "duckduckgo":
        return True
    if config["search_provider"] == "brave":
        return bool(profile["credential_ref"])
    return config.get("discover_sources", False) or f"{config.get('language', 'en')}.wikipedia.org" in config["allowed_hosts"]


async def submit_research(store, integrations, project, conversation, prompt, max_tokens, actor, *, strength=None):
    plan = {
        "strategy": "research", "version": 1, "mode": "workflow",
        "rationale": "Check the question against public sources.",
        "nodes": [{"id": "research", "agent": "research", "kind": "research", "objective": prompt,
                   "dependencies": [], "capabilities": ["research.run"]}],
        "acceptance_criteria": [{"id": "sources", "description": "Return evidence from the approved web check."}],
    }
    record = store.create_run(project, conversation, prompt, "auto", max_tokens, actor=actor, plan=plan, strength=strength)
    run_id = record["id"]
    store.start(run_id)
    try:
        sources = public_source_urls(prompt)
        hosts = {host_of(url) for url in sources}
        query = prompt.strip()
        maximum = 500 if sources else 360
        if not 5 <= len(query) <= maximum:
            raise IntegrationError("research_query_length", f"Use a public research question between 5 and {maximum} characters.")
        profiles = integrations.state.chat_web_profiles(project)
        integration = next((row for row in profiles if _can_check(row, hosts)), None)
        if integration is None:
            raise IntegrationError("research_unavailable",
                                   "Enable a web integration with the required source hosts or search provider for this project.")
        await integrations.request_chat_research(project, integration["id"],
                                                 {"query": query, "sources": sources, "limit": len(sources) or 3},
                                                 actor, run_id)
    except KeyError:
        # The selected integration can be removed between discovery and staging.
        store.finish(run_id, "failed", error={"code": "research_unavailable",
                     "message": "The project web integration is no longer available.", "retryable": False})
    except IntegrationError as error:
        store.finish(run_id, "failed", error={"code": error.code, "message": str(error), "retryable": False})
    return store.run(project, conversation, run_id)
