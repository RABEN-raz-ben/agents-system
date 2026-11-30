"""Factory for host-reviewed, versioned integration implementations."""

import re

from .github_api import GitHubProvider
from .http_api import FixedHTTP
from .mcp import build_mcp
from .public_sources import WebProvider
from .sdk import Capability, IntegrationError


class ProviderRegistry:
    def __init__(self, additional=None):
        self._factories = {"web": WebProvider, "http": FixedHTTP, "github": GitHubProvider,
                           "infrastructure": self._infrastructure, "mcp": build_mcp}
        for name, factory in (additional or {}).items():
            if (not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", name) or name in self._factories
                    or not callable(factory)):
                raise ValueError("Invalid host integration adapter registration")
            self._factories[name] = factory

    @staticmethod
    def _infrastructure(config):
        return FixedHTTP(config, infrastructure=True)

    @property
    def kinds(self):
        return tuple(self._factories)

    def build(self, kind, config):
        if kind not in self._factories:
            raise IntegrationError("invalid_config", "Unknown integration provider")
        provider = self._factories[kind](config)
        capabilities = provider.capabilities
        if (not isinstance(capabilities, dict) or not 1 <= len(capabilities) <= 64
                or any(not isinstance(capability, Capability) or name != capability.name
                       for name, capability in capabilities.items())):
            raise ValueError("Invalid host integration capabilities")
        return provider


def build_provider(kind, config):
    return ProviderRegistry().build(kind, config)
