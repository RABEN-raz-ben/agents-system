"""Install the repository-local Git hooks or check the current committed tree."""

import argparse
import os
from pathlib import Path
from shlex import join
import subprocess
import sys
import tempfile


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
runner=$(mktemp "${TMPDIR:-/tmp}/relay-commit.XXXXXXXX")
trap 'rm -f "$runner"' EXIT
git show "$sha:scripts/commit_checks.py" > "$runner"
"$python" -I "$runner" --revision "$sha"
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
            command = join([".venv/bin/python", *receipt["command"][1:]])
            print(f"Reproduce on this revision with {command}.", file=sys.stderr)
    return int(failed)


def check_revision(sha):
    print(f"Testing committed revision {sha}", flush=True)
    # Discard the temporary index and Git directory supplied by a commit hook.
    local_names = subprocess.check_output(["git", "rev-parse", "--local-env-vars"], text=True).splitlines()
    env = {key: value for key, value in os.environ.items() if key not in local_names}
    with tempfile.TemporaryDirectory(prefix="relay-commit-") as snapshot:
        git = ["git", "-c", "core.hooksPath=/dev/null"]
        # A temporary directory may live on a separate device from the repository.
        subprocess.run([*git, "clone", "--quiet", "--no-hardlinks", "--no-checkout", ".", snapshot],
                       env=env, check=True)
        subprocess.run([*git, "checkout", "--quiet", "--detach", sha], cwd=snapshot, env=env, check=True)
        return subprocess.run([sys.executable, "-E", "-s", "-m", "scripts.commit_checks", "--snapshot"],
                              cwd=snapshot, env=env).returncode


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--install", action="store_true", help="install repository-local Git hooks")
    mode.add_argument("--snapshot", action="store_true", help=argparse.SUPPRESS)
    mode.add_argument("--revision", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.install:
        install()
    elif args.snapshot:
        sys.exit(check_snapshot())
    elif args.revision:
        sys.exit(check_revision(args.revision))
    else:
        sys.exit(subprocess.run(["sh", "-c", HOOK]).returncode)
