"""Plan offline checks for pushed commits that the branch-tip jobs do not cover."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys


MAX_REVISIONS = 4096  # Up to 16 revisions per hosted job at the maximum matrix size.
RETRY = "On a temporary branch, push the affected revisions in smaller batches to run their checks."


def git_push_range(before, tip):
    if not isinstance(before, str) or not re.fullmatch(r"[0-9a-f]{40}", before) or before == "0" * 40:
        raise ValueError("GitHub omitted the full commit list and there is no previous branch tip. " + RETRY)
    try:
        output = subprocess.run(["git", "rev-list", "--reverse", "--topo-order",
                                 f"--max-count={MAX_REVISIONS + 1}", f"{before}..{tip}"],
                                capture_output=True, text=True, check=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError("Unable to resolve the full range between the two push revisions. " + RETRY) from error
    revisions = output.stdout.splitlines()
    if len(revisions) > MAX_REVISIONS:
        raise ValueError(f"The push exceeds {MAX_REVISIONS} revisions. " + RETRY)
    return revisions


def revision_groups(event, tip):
    if not re.fullmatch(r"[0-9a-f]{40}", tip) or event.get("after") != tip:
        raise ValueError("The push event does not match the checked-out revision.")
    commits = event.get("commits")
    # GitHub caps the webhook array at 2048. Some events omit the total size.
    size = event.get("size")
    if (not isinstance(commits, list) or (size is not None and size != len(commits))
            or len(commits) > 2048 or (len(commits) == 2048 and size is None)):
        revisions = git_push_range(event.get("before"), tip)
        if size is not None and size != len(revisions):
            raise ValueError("The Git range and the reported push size disagree. " + RETRY)
    else:
        revisions = [commit.get("id") if isinstance(commit, dict) else None for commit in commits]
    if any(not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha) for sha in revisions):
        raise ValueError("Invalid commit ID in the push event.")
    if len(set(revisions)) != len(revisions):
        raise ValueError("Duplicate commit ID in the push event.")
    if revisions and tip not in revisions:
        raise ValueError("The pushed commit list is missing the branch tip.")
    if not revisions and not (event.get("created") or event.get("forced") or event.get("before") == tip):
        raise ValueError("GitHub supplied an empty commit list for a branch update.")
    earlier = [sha for sha in revisions if sha != tip]
    # Keep the Actions matrix within its 256-job limit even for a large push.
    width = max(1, (len(earlier) + 255) // 256)
    return [" ".join(earlier[i:i + width]) for i in range(0, len(earlier), width)]


def main():
    try:
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
        groups = revision_groups(event, os.environ["GITHUB_SHA"])
    except (OSError, ValueError) as error:
        sys.exit(str(error))
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        print("groups=" + json.dumps(groups), file=output)
    print(f"Queued {sum(len(group.split()) for group in groups)} intermediate revisions.")


if __name__ == "__main__":
    main()
