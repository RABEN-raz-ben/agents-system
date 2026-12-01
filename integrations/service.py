"""The approved boundary between project users and host-reviewed provider adapters."""

import asyncio
from dataclasses import replace

from execution.protocol import ExecutionError
from security.integration_vault import redact, variants

from . import browsing, research
from .net import NetworkDenied, host_of
from .providers import ProviderRegistry
from .sdk import Capability, IntegrationError, SDK_VERSION, WriteNotSent, canonical, mutating_action, validate_value
from .state import IntegrationState

class IntegrationService:
    def __init__(self, store, vault, gateway, broker, *, transport=None, providers=None):
        if transport is None:
            from .net import PublicHTTP
            transport = PublicHTTP()
        self.state = IntegrationState(store, vault)
        self.gateway = gateway
        self.broker = broker
        self.transport = transport
        self.providers = ProviderRegistry(providers)
        self.slots = asyncio.Semaphore(2)

    def _capabilities(self, kind, provider):
        capabilities = dict(provider.capabilities)
        if kind == "web":
            retrieval = capabilities["fetch"].destinations
            search = capabilities.get("search")
            domains = tuple(dict.fromkeys([*retrieval, *(search.destinations if search else ())]))
            capabilities["research.run"] = Capability(
                "research.run", "Gather and save a cited research report", research.INPUT, research.OUTPUT,
                timeout=85, max_bytes=30_000, destinations=domains,
                description="Send the approved public query to the configured search provider or read supplied URLs, then save a private document.",
            )
            if self.broker is not None:
                capabilities["browser.snapshot"] = Capability(
                    "browser.snapshot", "Inspect webpages in an isolated browser", browsing.INPUT, browsing.OUTPUT,
                    timeout=75, max_bytes=30_000, destinations=retrieval,
                    description="Retrieve approved public pages and replay them offline. Form interactions stay in the isolated browser.",
                )
        return capabilities

    def describe(self, profile):
        registered = profile["kind"] in self.providers.kinds
        capabilities = {}
        if registered:
            provider = self.providers.build(profile["kind"], profile["config"])
            capabilities = self._capabilities(profile["kind"], provider)
        return {key: profile[key] for key in ("id", "kind", "config", "revision", "updated_at")} | {
            "enabled": bool(profile["enabled"] and registered), "has_credential": bool(profile["credential_ref"]),
            "capabilities": [cap.describe() for cap in capabilities.values()],
        }

    def overview(self, project):
        return {"version": SDK_VERSION, "providers": list(self.providers.kinds),
                "features": {"browser": self.broker is not None},
                "integrations": [self.describe(item) for item in self.state.list(project)],
                "approvals": self.state.approvals(project)}

    def install(self, project, key, kind, config, actor):
        canonical(config, max_bytes=48_000)
        self.providers.build(kind, config)
        return self.describe(self.state.install(project, key, kind, config, actor))

    def configure(self, project, key, config, actor):
        existing = self.state.get(project, key)
        canonical(config, max_bytes=48_000)
        self.providers.build(existing["kind"], config)
        return self.describe(self.state.configure(project, key, config, actor, epoch=existing["epoch"]))

    def enable(self, project, key, enabled, actor):
        if enabled and self.state.get(project, key)["kind"] not in self.providers.kinds:
            raise IntegrationError("capability_denied", "The host integration adapter is unavailable")
        return self.describe(self.state.enable(project, key, enabled, actor))

    def rotate(self, project, key, secret, actor):
        return self.describe(self.state.rotate(project, key, secret, actor))

    @staticmethod
    def _review_action(provider, capability, arguments):
        if capability.name == "research.run" and arguments.get("sources"):
            urls = arguments["sources"]
        elif capability.name == "research.run":
            search_targets = provider.approval_targets("search", {"query": arguments["query"]})
            allowed = provider.capabilities["fetch"].destinations
            return replace(capability, effect="external_communication",
                           destinations=tuple(dict.fromkeys([*search_targets, *allowed])))
        elif capability.name == "browser.snapshot":
            browsing.browser_check(arguments)
            urls = [arguments["url"], *arguments.get("additional_urls", [])]
        else:
            review = getattr(provider, "approval_targets", None)
            if review is not None:
                return replace(capability, destinations=review(capability.name, arguments))
            return capability
        allowed = provider.capabilities["fetch"].destinations
        try:
            destinations = {host_of(url) for url in urls}
        except NetworkDenied as error:
            raise IntegrationError("destination_denied", "Use approved public HTTPS destinations") from error
        if not destinations.issubset(allowed):
            raise IntegrationError("destination_denied", "Use approved public HTTPS destinations")
        return replace(capability, destinations=tuple(dict.fromkeys(urls)))

    def request(self, project, integration, name, arguments, actor, *, idempotency_key=None):
        profile, _, _, capability = self._configured_action(project, integration, name, arguments)
        return self.state.request(profile, capability, arguments, actor, idempotency_key=idempotency_key)

    def prepare_pull_request(self, project, integration, issue, base, head, comparison, actor):
        profile = self.state.get(project, integration)
        if not profile["enabled"] or profile["kind"] != "github" or not profile["config"].get("write"):
            raise IntegrationError("capability_denied", "Choose a project GitHub integration approved for draft pull requests")
        issue = self.state.completed_read(profile, issue, "issue.inspect")
        target = self.state.completed_read(profile, base, "branch.inspect")
        feature = self.state.completed_read(profile, head, "branch.inspect")
        changes = self.state.completed_read(profile, comparison, "compare.inspect")
        if (issue["state"] != "open" or target["name"] != profile["config"].get("base_branch", "main")
                or not feature["name"].startswith("relay/") or target["sha"] == feature["sha"]
                or (target["sha"], feature["sha"]) != (changes["base"], changes["head"])):
            raise IntegrationError("conflict", "Review the open issue and the same exact base, branch and comparison")
        title = f"Review #{issue['number']}: {' '.join(issue['title'].split())}"[:240]
        lines = [f"Related issue #{issue['number']}", "", f"Changes from `{target['sha']}` to `{feature['sha']}`", ""]
        lines.extend(f"- `{f['path']}` (+{f['additions']}, -{f['deletions']})" for f in changes["files"])
        args = {"branch": feature["name"].removeprefix("relay/"), "head_sha": feature["sha"],
                "base_sha": target["sha"], "title": title, "body": "\n".join(lines)}
        provider = self.providers.build("github", profile["config"])
        capability = provider.capabilities["pull.create_pinned"]
        validate_value(capability.input_schema, args)
        reviewed = self._review_action(provider, capability, args)
        return self.state.request(profile, reviewed, args, actor)

    def _configured_action(self, project, integration, name, arguments):
        profile = self.state.get(project, integration)
        if not profile["enabled"]:
            raise IntegrationError("disabled", "The integration is disabled")
        provider = self.providers.build(profile["kind"], profile["config"])
        capability = self._capabilities(profile["kind"], provider).get(name)
        if capability is None:
            raise IntegrationError("capability_denied", "Capability is not granted to this integration")
        validate_value(capability.input_schema, arguments)
        return profile, provider, capability, self._review_action(provider, capability, arguments)

    @staticmethod
    def _automation_scope(profile, reviewed, *, unattended):
        if unattended and (profile["kind"] not in {"github", "http", "infrastructure"} or reviewed.effect != "read"):
            raise IntegrationError("approval_required", "This operation needs a separate one-use approval")
        return {"integration": profile["id"], "revision": profile["revision"], "epoch": profile["epoch"],
                "capability": reviewed.name, "effect": reviewed.effect, "destinations": list(reviewed.destinations)}

    def _scoped_credential(self, profile, arguments):
        secret = None
        if profile["credential_ref"]:
            try:
                secret = self.state.vault.get(profile["credential_ref"])
            except (OSError, ValueError) as error:
                raise IntegrationError("credential_unavailable", "The integration credential is unavailable") from error
        if redact(arguments, variants(secret)) != arguments:
            raise IntegrationError("sensitive_input", "Use the credential store for credentials")
        return secret

    def automation_scope(self, project, integration, name, arguments, *, unattended):
        profile, _, _, reviewed = self._configured_action(project, integration, name, arguments)
        self._scoped_credential(profile, arguments)
        return self._automation_scope(profile, reviewed, unattended=unattended)

    def _fetch_scope(self, profile, reviewed, url):
        if (profile["kind"] != "web" or reviewed.name != "fetch" or reviewed.effect != "read"
                or profile["credential_ref"] or "?" in url or reviewed.destinations != (f"GET {url}",)):
            raise IntegrationError("capability_denied", "Scheduled research requires a credential-free exact public source")
        return self._automation_scope(profile, reviewed, unattended=False)

    def automation_fetch_scope(self, project, integration, url):
        profile, _, _, reviewed = self._configured_action(project, integration, "fetch", {"url": url})
        return self._fetch_scope(profile, reviewed, url)

    def automation_issue_scope(self, project, integration):
        profile, _, _, reviewed = self._configured_action(project, integration, "issues.list", {})
        if profile["kind"] != "github":
            raise IntegrationError("capability_denied", "Choose an approved GitHub repository")
        self._scoped_credential(profile, {})
        return profile["config"]["repository"], self._automation_scope(profile, reviewed, unattended=True)

    async def automation_fetch(self, project, integration, url, scope):
        return await self._scheduled_read(project, integration, "fetch", {"url": url}, scope, source_fetch=True)

    def automation_request(self, project, integration, name, arguments, scope, *, idempotency_key=None):
        profile, _, _, reviewed = self._configured_action(project, integration, name, arguments)
        if self._automation_scope(profile, reviewed, unattended=False) != scope:
            raise IntegrationError("scope_changed", "The approved integration scope has changed")
        return self.state.request(profile, reviewed, arguments, "automation", idempotency_key=idempotency_key)

    async def automation_read(self, project, integration, name, arguments, scope):
        return await self._scheduled_read(project, integration, name, arguments, scope, source_fetch=False)

    async def _scheduled_read(self, project, integration, name, arguments, scope, *, source_fetch):
        try:
            await asyncio.wait_for(self.slots.acquire(), timeout=2)
        except TimeoutError as error:
            raise IntegrationError("busy", "The integration worker pool is busy") from error
        try:
            profile, provider, capability, reviewed = self._configured_action(project, integration, name, arguments)
            current = (self._fetch_scope(profile, reviewed, arguments["url"]) if source_fetch
                       else self._automation_scope(profile, reviewed, unattended=True))
            if current != scope:
                raise IntegrationError("scope_changed", "The approved integration scope has changed")
            secret = None if source_fetch else self._scoped_credential(profile, arguments)
            try:
                async with asyncio.timeout(capability.timeout):
                    outcome = await provider.invoke(name, arguments, credential=secret, transport=self.transport)
            except TimeoutError as error:
                raise IntegrationError("timeout", "The approved integration read reached its deadline") from error
            validate_value(capability.output_schema, outcome)
            sanitized = redact(outcome, variants(secret))
            canonical(sanitized, max_bytes=capability.max_bytes)
            return sanitized
        finally:
            self.slots.release()

    async def decide(self, project, key, approve, actor, *, acknowledge_branch_race=False):
        # Bound the wait for an integration slot. A busy response leaves approval pending.
        try:
            await asyncio.wait_for(self.slots.acquire(), timeout=2)
        except TimeoutError as error:
            raise IntegrationError("busy", "The integration worker pool is busy") from error
        try:
            item, profile, secret = self.state.claim(project, key, approve, actor,
                                                   acknowledge_branch_race=acknowledge_branch_race)
            if profile is None:
                return item
            issued = False
            mutation = mutating_action(profile["kind"], item["capability"], item["effect"])
            try:
                provider = self.providers.build(profile["kind"], profile["config"])
                capability = self._capabilities(profile["kind"], provider).get(item["capability"])
                if capability is None:
                    raise IntegrationError("capability_denied", "The capability is no longer registered")
                validate_value(capability.input_schema, item["arguments"])
                private = variants(secret)
                async with asyncio.timeout(capability.timeout):
                    if capability.name == "research.run":
                        result = await research.run(
                            provider, item["arguments"], credential=secret, transport=self.transport,
                            private=private, gateway=self.gateway,
                        )
                    elif capability.name == "browser.snapshot":
                        result = await browsing.run(provider, item["arguments"], transport=self.transport,
                                                    broker=self.broker, project=project)
                    else:
                        issued = mutation
                        result = await provider.invoke(capability.name, item["arguments"], credential=secret,
                                                       transport=self.transport)
                validate_value(capability.output_schema, result)
                result = redact(result, private)
                canonical(result, max_bytes=capability.max_bytes)
                if capability.name == "research.run":
                    return self.state.finish(item, actor, result=result, note=result)
                if capability.name == "browser.snapshot" and result["observation"].get("passed") is not True:
                    return self.state.finish(item, actor, result=result, error={
                        "code": "browser_verification_failed", "message": "The isolated browser checks did not pass",
                    })
                return self.state.finish(item, actor, result=result)
            except asyncio.CancelledError:
                self.state.finish(item, actor, uncertain=issued,
                                  error={"code": "interrupted", "message": "Approved execution was interrupted"})
                raise
            except Exception as error:
                if isinstance(error, TimeoutError):
                    detail = {"code": "timeout", "message": "Approved action reached its deadline"}
                elif isinstance(error, (IntegrationError, ExecutionError)):
                    detail = redact({"code": error.code, "message": str(error)}, variants(secret))
                else:
                    detail = {"code": "execution_failed", "message": "Approved integration action failed"}
                uncertain = issued and not isinstance(error, WriteNotSent)
                if mutation:
                    detail["dispatch"] = "unknown" if uncertain else "not_sent"
                return self.state.finish(item, actor, error=detail, uncertain=uncertain)
        finally:
            self.slots.release()
