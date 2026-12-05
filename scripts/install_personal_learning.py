"""Install the personal learning controller as a private macOS LaunchAgent."""

import argparse
import asyncio
import json
import os
import plistlib
import subprocess
import sys
from pathlib import Path

from relay_cluster.client import WORKER_ID, CoordinatorClient, coordinator_origin

LABEL = "com.relay.personal-learning"
ROOT = Path(__file__).resolve().parents[1]


def run(*args, cwd=None, **kwargs):
    return subprocess.run(args, cwd=cwd, check=True, **kwargs)


def launch_agent(runtime, config, log):
    return {
        "Label": LABEL,
        "ProgramArguments": [str(runtime / ".venv/bin/python"), "-m",
                             "relay_cluster.personal_learning_worker", str(config)],
        "WorkingDirectory": str(runtime),
        "RunAtLoad": True,
        "StartInterval": 60,
        "ExitTimeOut": 120,
        "StandardOutPath": str(log),
        "StandardErrorPath": str(log),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", required=True)
    parser.add_argument("--worker-id", required=True)
    parser.add_argument("--token-file", required=True, type=Path)
    parser.add_argument("--study-revision", help="Full Git SHA pinned by an existing study")
    opts = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("The personal learning controller installer requires macOS")
    if opts.token_file.stat().st_mode & 0o077:
        parser.error("The Worker token file must be private")
    token = opts.token_file.read_text().strip()
    if not WORKER_ID.fullmatch(opts.worker_id):
        parser.error("Invalid Worker identifier")
    origin = coordinator_origin(opts.origin)
    if not origin.startswith("https://"):
        parser.error("The macOS controller requires an HTTPS origin")
    # Validate the credential format without making a request or printing the token.
    async def validate():
        async with CoordinatorClient(origin, opts.worker_id, token):
            pass
    asyncio.run(validate())

    os.umask(0o077)
    sha = run("git", "rev-parse", "HEAD", cwd=ROOT, capture_output=True, text=True).stdout.strip()
    if run("git", "status", "--porcelain", cwd=ROOT, capture_output=True, text=True).stdout:
        parser.error("Use a clean release checkout")
    study_revision = opts.study_revision or sha
    if len(study_revision) != 40 or any(c not in "0123456789abcdef" for c in study_revision):
        parser.error("Use a full lowercase Git SHA for the study revision")
    home = Path.home()
    support = home / "Library/Application Support/Relay/PersonalLearning"
    support.mkdir(mode=0o700, parents=True, exist_ok=True)
    support.chmod(0o700)
    plist = home / "Library/LaunchAgents" / f"{LABEL}.plist"
    if plist.exists():
        parser.error(f"An installation already exists at {plist}")
    runtime = support / sha
    if not runtime.exists():
        runtime.mkdir()
        run("git", "init", "-q", str(runtime))
    run("git", "fetch", "-q", "--depth=1", ROOT.as_uri(), sha, cwd=runtime)
    run("git", "switch", "-q", "--detach", "FETCH_HEAD", cwd=runtime)
    worker_checkout = runtime
    if study_revision != sha:
        worker_checkout = support / f"study-{study_revision}"
        run("git", "fetch", "-q", "--depth=1", ROOT.as_uri(), study_revision, cwd=runtime)
        if not worker_checkout.exists():
            run("git", "worktree", "add", "-q", "--detach", str(worker_checkout),
                study_revision, cwd=runtime)
    for checkout, revision in ((runtime, sha), (worker_checkout, study_revision)):
        dirty = run("git", "status", "--porcelain", cwd=checkout,
                    capture_output=True, text=True).stdout
        head = run("git", "rev-parse", "HEAD", cwd=checkout,
                   capture_output=True, text=True).stdout.strip()
        if dirty or head != revision:
            parser.error("The installed checkout differs from its pinned revision")
    run(sys.executable, "-m", "venv", str(runtime / ".venv"))
    run(str(runtime / ".venv/bin/python"), "-m", "pip", "install",
        "--disable-pip-version-check", "-r", str(runtime / "infrastructure/pip-bootstrap.txt"))
    run(str(runtime / ".venv/bin/python"), "-m", "pip", "install",
        "--disable-pip-version-check", "-r", str(runtime / "requirements.txt"))

    config = support / "controller.json"
    with config.open("x") as file:
        json.dump({"origin": origin, "worker_id": opts.worker_id, "token": token,
                   "worker_checkout": str(worker_checkout)}, file)
    plist.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with plist.open("xb") as file:
        plistlib.dump(launch_agent(runtime, config, support / "controller.log"), file)
    try:
        run("launchctl", "bootstrap", f"gui/{os.getuid()}", str(plist))
    except subprocess.CalledProcessError:
        plist.unlink()
        config.unlink()
        raise
    print("Relay checks the website for personal learning instructions every minute.")


if __name__ == "__main__":
    main()
