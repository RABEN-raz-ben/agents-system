"""Install the repository-local Git hooks or check the current committed tree."""

import argparse
import os
from pathlib import Path
import subprocess
import sys


# Git invokes this installed bootstrap even during a partial commit. Locate the
# runner in the committed tree, since working files may be edited or removed.
HOOK = """#!/bin/sh
set -eu
# A squash merge leaves its result in the index without creating a commit.
[ "${1:-}" != 1 ] || exit 0
sha=$(git rev-parse --verify HEAD)
git cat-file -e "$sha:scripts/commit_checks.py" 2>/dev/null || exit 0
python="$PWD/.venv/bin/python"
if [ ! -x "$python" ]; then
    echo 'Relay commit checks need ./scripts/setup in this worktree.' >&2
    exit 1
fi
echo "Testing committed revision $sha"
snapshot=$(mktemp -d "${TMPDIR:-/tmp}/relay-commit.XXXXXXXX")
trap 'rm -rf "$snapshot"' EXIT
# Git supplies an alternate index on partial commits.
unset $(git rev-parse --local-env-vars)
git -c core.hooksPath=/dev/null clone --quiet --local --no-checkout . "$snapshot"
git -C "$snapshot" -c core.hooksPath=/dev/null checkout --quiet --detach "$sha"
cd "$snapshot"
"$python" -E -s -m scripts.commit_checks --snapshot
"""


def install():
    if not Path(".git").exists():
        return
    if subprocess.run(["git", "config", "--get", "core.hooksPath"], stdout=subprocess.DEVNULL).returncode == 0:
        print("Custom Git hooks directory in use. See TESTING.md to enable local commit checks.")
        return
    hooks = Path(subprocess.check_output(["git", "rev-parse", "--git-path", "hooks"], text=True).strip())
    hooks.mkdir(parents=True, exist_ok=True)
    for name in ("post-commit", "post-merge"):
        hook = hooks / name
        try:
            with hook.open("x") as target:
                target.write(HOOK)
                os.fchmod(target.fileno(), 0o755)
        except FileExistsError:
            if hook.is_symlink() or not hook.is_file() or hook.read_bytes() != HOOK.encode():
                print(f"Existing {name} hook preserved. See TESTING.md to enable local commit checks.")
                continue
            if not os.access(hook, os.X_OK):
                print(f"The installed Relay {name} hook needs execute permission.")
                continue
        print(f"Local Relay {name} checks enabled.")


def check_snapshot():
    from scripts.validation_evidence import measure

    tiers = ("unit", "integration") if sys.platform.startswith("linux") else ("unit",)
    failed = False
    for tier in tiers:
        receipt = measure(tier)
        counts = receipt.get("counts", {})
        print(f"{tier} {receipt['status']} for {receipt['commit_sha']} ({counts.get('run', 0)} tests)", flush=True)
        if receipt["status"] != "VERIFIED":
            failed = True
            print(f"Reproduce on this revision with .venv/bin/python -m scripts.test_offline {tier}.",
                  file=sys.stderr)
    return int(failed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--install", action="store_true", help="install repository-local Git hooks")
    mode.add_argument("--snapshot", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.install:
        install()
    elif args.snapshot:
        sys.exit(check_snapshot())
    else:
        sys.exit(subprocess.run(["sh", "-c", HOOK]).returncode)
