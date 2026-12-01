"""Check a running managed application in Chromium and save private desktop and mobile screenshots."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import httpx

ROOT = Path(__file__).resolve().parents[1]


def access(relay_url, project, token):
    relay = urlsplit(relay_url)
    if (relay.scheme != "http" or relay.hostname not in {"localhost", "127.0.0.1", "::1"} or not relay.port
            or relay.path not in {"", "/"} or relay.username or relay.password or relay.query or relay.fragment
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}", project)):
        raise ValueError("Expected a loopback Relay URL and a managed project")
    route = f"/api/projects/{project}/engineering"
    with httpx.Client(base_url=relay_url, headers={"Authorization": "Bearer " + token},
                      trust_env=False, follow_redirects=False, timeout=12) as client:
        def call(endpoint, name, approval=None):
            data = {"operation": "application." + name, "arguments": {}}
            if approval:
                data["approval"] = approval
            response = client.post(route + "/" + endpoint, json=data)
            if not response.is_success:
                raise RuntimeError(f"Relay rejected {name} (HTTP {response.status_code})")
            return response.json()

        status = call("actions", "status")
        if status["status"] != "running":
            raise RuntimeError("Start the managed application before checking its preview")
        challenge = call("approval", "access")
        if (challenge.get("project") != project or challenge.get("operation") != "application.access"
                or challenge.get("arguments") != {} or not re.fullmatch(r"[0-9a-f]{64}", challenge.get("approval", ""))):
            raise RuntimeError("Access challenge does not match this project")
        review = challenge.get("review", {})
        if (review.get("revision"), review.get("instance_id"), review.get("status")) != (
                status["revision"], status["instance_id"], "running"):
            raise RuntimeError("The running application changed during access review")
        private = call("actions", "access", challenge["approval"])
        if private["revision"] != status["revision"] or private.get("instance_id") != status.get("instance_id"):
            raise RuntimeError("The running application changed during access review")
        return private


def chromium_check(script, cli, browser, payload, timeout=75):
    node = shutil.which("node")
    if not node:
        raise RuntimeError("Node is required for the installed Playwright CLI")
    with TemporaryDirectory(prefix="relay-app-browser-") as tmp:
        env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL", "TZ") if k in os.environ}
        env.update(XDG_CACHE_HOME=tmp + "/cache", XDG_CONFIG_HOME=tmp + "/config", TMPDIR=tmp, NO_UPDATE_NOTIFIER="1")
        result = subprocess.run([node, str(script)], input=json.dumps(dict(payload, cli=cli, browser=browser)),
                                text=True, capture_output=True, cwd=tmp, env=env, timeout=timeout, umask=0o077)
        if result.returncode:
            code = result.stderr.strip()
            code = code if re.fullmatch(r"[a-z_]{1,48}", code) else "private_browser_check_failed"
            raise RuntimeError("Chromium check failed: " + code)
        return json.loads(result.stdout)


def check(relay_url, project, token, output, cli, browser):
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    private = access(relay_url, project, token)
    result = chromium_check(ROOT / "scripts/application_preview.cjs", cli, browser,
                            {"url": private["url"], "password": private["credentials"]["reader"], "output": str(output.resolve())})
    for name in ("mobile.png", "desktop.png"):
        (output / name).chmod(0o600)
    return {**result, "revision": private["revision"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--relay-url", default="http://127.0.0.1:8780")
    parser.add_argument("--project", required=True)
    parser.add_argument("--output", type=Path, required=True, help="Fresh private screenshot directory")
    parser.add_argument("--cli", default="playwright-cli")
    parser.add_argument("--browser-executable")
    args = parser.parse_args()
    token = os.environ.get("ADMIN_TOKEN")
    cli = shutil.which(args.cli)
    candidates = (args.browser_executable,) if args.browser_executable else ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
    browser = next((resolved for name in candidates if (resolved := shutil.which(name))), None)
    if not token or not cli or not browser:
        parser.exit(2, "Requires ADMIN_TOKEN, the locked Playwright CLI and installed Chrome or Chromium.\n")
    try:
        result = check(args.relay_url, args.project, token, args.output, str(Path(cli).resolve()), str(Path(browser).absolute()))
    except (httpx.HTTPError, ValueError, KeyError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(1, "Preview check failed. " + (str(exc) if type(exc) is RuntimeError else type(exc).__name__) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
