"""Version-independent execution knobs that cannot grant capabilities."""

from dataclasses import asdict, dataclass


EVALUATION_MODES = ("model", "direct", "single_agent", "specialist", "multi_agent", "workflow", "dynamic", "auto")


@dataclass(frozen=True)
class DynamicStrategy:
    """Ceilings applied beneath the operator's run limits."""

    max_agents: int = 3
    max_parallel: int = 2
    max_replans: int = 1
    independent_review: bool = True

    def __post_init__(self):
        for key, lower, upper in (("max_agents", 1, 4), ("max_parallel", 1, 4), ("max_replans", 0, 1)):
            value = getattr(self, key)
            if type(value) is not int or not lower <= value <= upper:
                raise ValueError(f"Invalid strategy setting {key}")
        if type(self.independent_review) is not bool:
            raise ValueError("Invalid independent review setting")

    @classmethod
    def from_data(cls, data):
        if type(data) is not dict or data.keys() != cls.__dataclass_fields__.keys():
            raise ValueError("Invalid dynamic strategy fields")
        return cls(**data)

    @classmethod
    def from_env(cls, env):
        defaults = cls()
        fields = {
            "max_agents": "RELAY_DYNAMIC_MAX_AGENTS",
            "max_parallel": "RELAY_DYNAMIC_MAX_PARALLEL",
            "max_replans": "RELAY_DYNAMIC_MAX_REPLANS",
        }
        review = env.get("RELAY_DYNAMIC_INDEPENDENT_REVIEW", "1")
        if review not in {"0", "1"}:
            raise ValueError("RELAY_DYNAMIC_INDEPENDENT_REVIEW must be 0 or 1")
        try:
            limits = {field: int(env.get(key, getattr(defaults, field))) for field, key in fields.items()}
        except (ValueError, TypeError):
            raise ValueError("Adaptive workflow limits must be integers") from None
        return cls(**limits, independent_review=review == "1")

    def as_data(self):
        return asdict(self)


SINGLE_AGENT_STRATEGY = DynamicStrategy(max_agents=1, max_parallel=1, max_replans=0, independent_review=False)
