"""Operator-selected local model identity shared by acceptance checks."""

from dataclasses import dataclass
import re

from lab.local_inventory import inspect_inventory, validate_inventory_target


@dataclass(frozen=True)
class AcceptanceProfile:
    model: str = "qwen2.5:7b"
    endpoint: str = "http://127.0.0.1:11434/v1"
    expected_digest: str | None = None

    def __post_init__(self):
        validate_inventory_target(self.endpoint, (self.model,))
        if self.expected_digest is not None and (
            type(self.expected_digest) is not str or not re.fullmatch(r"sha256:[0-9a-f]{64}", self.expected_digest)
        ):
            raise ValueError("Expected digest must be a canonical SHA-256 identity")

    def inventory(self):
        pins, state = inspect_inventory(self.endpoint, (self.model,))
        observed = pins.get(self.model)
        if state == "installed" and self.expected_digest is not None and observed != self.expected_digest:
            return observed, "digest_mismatch"
        return observed, state

    def settings(self):
        return {"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": self.model, "MODEL_LOCAL_URL": self.endpoint,
                "MODEL_LOCAL_REQUIRE_RESPONSE_MODEL": "1", "MODEL_FALLBACK": "", "MODEL_ROUTES": "{}"}
