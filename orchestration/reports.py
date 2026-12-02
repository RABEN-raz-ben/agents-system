"""The only output schema consumed by the orchestrator. Fields are inert text."""

from __future__ import annotations

import json
from dataclasses import dataclass

from orchestration.planning import Node
from orchestration.roles import valid_role


class InvalidReport(ValueError):
    pass


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise InvalidReport("Duplicate report field")
    return fields


def _valid_text(value, limit: int) -> bool:
    if not isinstance(value, str) or not value.strip() or len(value) > limit or "\x00" in value:
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


@dataclass(frozen=True)
class Report:
    summary: str
    findings: list[str]
    limitations: list[str]
    delegate_role: str | None = None

    @classmethod
    def parse(cls, text: str, *, allow_delegate_role: bool = False) -> Report:
        if not isinstance(text, str) or len(text) > 24_000:
            raise InvalidReport("Response exceeds the report limit")
        body = text.strip()
        opening, newline, rest = body.partition("\n")
        if newline and opening.rstrip().casefold() in {"```", "```json"} and rest.endswith("\n```"):
            body = rest[:-4]
        try:
            fields = json.loads(body, object_pairs_hook=_unique_fields)
        except InvalidReport:
            raise
        except (ValueError, RecursionError):
            raise InvalidReport("Expected one JSON report") from None
        delegate_role = None
        if isinstance(fields, dict) and allow_delegate_role and "delegate_role" in fields:
            delegate_role = fields.pop("delegate_role")
            if not valid_role(delegate_role):
                raise InvalidReport("Invalid child role")
            delegate_role = delegate_role.strip()
        if not isinstance(fields, dict) or set(fields) != {"summary", "findings", "limitations"}:
            raise InvalidReport("Expected summary, findings and limitations")
        summary = fields["summary"]
        if not _valid_text(summary, 3000):
            raise InvalidReport("Invalid report summary")
        for key in ("findings", "limitations"):
            values = fields[key]
            if (not isinstance(values, list) or len(values) > 8
                    or any(not _valid_text(item, 1000) for item in values)):
                raise InvalidReport(f"Invalid report {key}")
        return cls(summary.strip(), fields["findings"], fields["limitations"], delegate_role)

    def as_data(self) -> dict:
        return {"summary": self.summary, "findings": self.findings, "limitations": self.limitations}

    def display(self) -> str:
        lines = [self.summary, *(f"• {item}" for item in self.findings)]
        lines.extend(f"Limit: {item}" for item in self.limitations)
        return "\n".join(lines)


@dataclass(frozen=True)
class Contribution:
    node: Node
    report: Report

    def context(self) -> dict:
        return {**self.node.metadata(), "report": self.report.as_data()}


def consolidated(manager: Report, contributions: list[Contribution]) -> str:
    lines = [manager.display()]
    lines.extend(f"{item.node.assigned_role or item.node.agent.label}\n{item.report.display()}" for item in contributions)
    return "\n\n".join(lines)
