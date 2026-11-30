"""Compose service names and gateway routing for private server profiles."""

SERVICES = {"mock": None, "cpu": "ollama-cpu", "gpu": "ollama-gpu", "vllm": "vllm"}


def routing(profile):
    if profile not in SERVICES:
        raise ValueError("Invalid RELAY_PROFILE (mock, cpu, gpu or vllm)")
    endpoint = "http://vllm:8000/v1" if profile == "vllm" else "http://ollama:11434/v1"
    return {
        "RELAY_PROFILE": profile,
        "MODEL_PROVIDER": "mock" if profile == "mock" else "local",
        "COMPOSE_MODEL_URL": endpoint,
        "COMPOSE_MODEL_SERVICE": "vllm" if profile == "vllm" else "ollama",
    }
