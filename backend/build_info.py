"""Bounded checkout facts for authenticated diagnostic reports."""

from functools import cache
from pathlib import Path
import re
import subprocess


@cache
def source_checkout(root: Path) -> dict:
    return read_source_checkout(root)


def read_source_checkout(root: Path) -> dict:
    # Packaged installs may have no Git checkout. Never search ancestor repos.
    if not (root / ".git").exists():
        return {}
    git = ["git", "-c", "core.fsmonitor=false"]
    try:
        head = subprocess.run(
            [*git, "rev-parse", "--verify", "HEAD"], cwd=root,
            capture_output=True, timeout=1, check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return {}
    if not re.fullmatch(rb"[a-f0-9]{40}(?:[a-f0-9]{24})?", head):
        return {}

    commit = head.decode("ascii")
    source: dict[str, str | bool] = {"commit": commit}
    try:
        result = subprocess.run(
            [*git, "diff", "--no-ext-diff", "--quiet", "--ignore-submodules=all", commit, "--"],
            cwd=root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1,
        )
    except (OSError, subprocess.SubprocessError):
        return source
    if result.returncode in (0, 1):
        source["tracked_changes"] = result.returncode == 1
    return source
