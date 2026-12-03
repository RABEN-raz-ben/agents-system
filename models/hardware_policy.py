"""Opt-in configuration for resource-aware local inference."""

from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class HardwarePolicy:
    mode: str
    profile: str | None
    engine: str
    parallel_limit: int | None
    context_limit: int
    loaded_limit: int
    engine_parallel: int | None

    @classmethod
    def from_env(cls, env, url):
        if not (mode := env.get("MODEL_HARDWARE_MODE")):
            return None
        from .resources import MODES, PROFILES

        profile = (env.get("MODEL_HARDWARE_PROFILE") or "").upper() or None
        endpoint = urlsplit(url)
        engine = env.get("MODEL_LOCAL_ENGINE") or (
            "ollama" if endpoint.port == 11434 or endpoint.hostname == "ollama"
            else "vllm" if endpoint.hostname == "vllm" else "compatible"
        )
        parallel = int(env["MODEL_LOCAL_MAX_PARALLEL"]) if env.get("MODEL_LOCAL_MAX_PARALLEL") else None
        context = int(env.get("MODEL_CONTEXT_TOKENS") or 4096)
        loaded = int(env.get("MODEL_LOCAL_MAX_DISTINCT_MODELS") or 1)
        engine_parallel = int(env["MODEL_ENGINE_PARALLEL"]) if env.get("MODEL_ENGINE_PARALLEL") else None
        if (mode not in MODES or profile is not None and profile not in PROFILES
                or engine not in {"ollama", "vllm", "mlx", "llama.cpp", "compatible"}
                or parallel is not None and not 1 <= parallel <= 64 or not 512 <= context <= 2_000_000
                or not 1 <= loaded <= 64 or engine_parallel is not None and not 1 <= engine_parallel <= 64):
            raise ValueError("Invalid hardware inference limits or mode")
        return cls(mode, profile, engine, parallel, context, loaded, engine_parallel)
