"""Bounded, descriptive assignments shared by both orchestration paths."""

ROLE_LIMIT = 96


def valid_role(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and len(value) <= ROLE_LIMIT and value.isprintable()


def task_role(objective: str) -> str:
    # Keep a short, single-line remit when model planning is unavailable.
    return " ".join("".join(c if c.isprintable() else " " for c in objective).split())[:ROLE_LIMIT] or "Task analysis"
