"""Pair Chrome on this Mac with the local Relay operator account."""

import argparse
from http.client import HTTPConnection, HTTPException
import subprocess
import sys
import time

from scripts.config import ROOT
from security.mac_login import PAIR_SECONDS, begin_pairing, pairing_completed, revoke


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revoke", action="store_true", help="Disable the current Mac pairing")
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.exit(1, "Run this command on the Mac that hosts Relay.\n")
    path = ROOT / ".env.mac-login.sqlite3"
    if args.revoke:
        revoke(path)
        print("Mac quick sign-in disabled.")
        return

    connection = HTTPConnection("127.0.0.1", 8780, timeout=3)
    try:
        connection.request("HEAD", "/mac-login.js")
        response = connection.getresponse()
        if response.status != 200:
            parser.exit(1, "Start the updated local Relay server before pairing Chrome.\n")
    except (OSError, HTTPException):
        parser.exit(1, "Start Relay on this Mac before pairing Chrome.\n")
    finally:
        connection.close()

    code = begin_pairing(path)
    # The fragment is a short-lived, single-use invitation. Chrome omits it
    # from HTTP requests and the login page removes it from browser history.
    # Open a new document even if a Relay tab is already open. Supplying the
    # script on stdin also keeps the invitation out of process arguments.
    script = f'''tell application "Google Chrome"
        activate
        if (count of windows) is 0 then make new window
        make new tab at end of tabs of front window with properties {{URL:"http://127.0.0.1:8780/#relay-pair={code}"}}
    end tell'''
    if subprocess.run(["/usr/bin/osascript", "-"], input=script, text=True,
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
        parser.exit(1, "Chrome could not be opened. Run pairing again once Chrome is available.\n")
    deadline = time.monotonic() + PAIR_SECONDS
    while time.monotonic() < deadline:
        if pairing_completed(path, code):
            print("Chrome redeemed the invitation. The login screen confirms when quick sign-in is ready.")
            return
        time.sleep(0.5)
    parser.exit(1, "The invitation expired. Run the command again on this Mac.\n")


if __name__ == "__main__":
    main()
