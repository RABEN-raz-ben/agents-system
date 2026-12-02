"""Run the website, repository and two-turn CRM acceptance gates against one installed model."""

import argparse
from dataclasses import replace
from pathlib import Path
import re

from scripts import accept_managed_crm, accept_repository_model, accept_website
from scripts.acceptance_profile import AcceptanceProfile
from scripts.validation_evidence import revision, write_receipt


def matches_candidate(receipt, lane, revision_sha, profile, image):
    model = receipt.get("model") or {}
    return (receipt.get("commit_sha") == revision_sha == receipt.get("end_commit_sha")
            and receipt.get("dirty_before") is False and receipt.get("dirty_after") is False
            and model.get("name") == profile.model and model.get("endpoint") == profile.endpoint
            and model.get("provider") == "local" and model.get("digest") == profile.expected_digest
            and model.get("inventory") == "installed" and (lane == "crm" or receipt.get("image_id") == image))


def qualify(output, profile, *, image, cli, run):
    if image is not None and not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise ValueError("Select a full immutable execution image ID")
    if run and profile.expected_digest is None:
        raise ValueError("Review the local manifest and supply --expected-digest for a live attempt")
    start, dirty = revision()
    if run and dirty:
        raise ValueError("Run delivery qualification on a clean candidate revision")
    # Reserve this attempt before launching any service. An interrupted or repeated run
    # cannot replace an earlier receipt or its privately exported application.
    output.mkdir(mode=0o700, parents=False, exist_ok=False)
    pin, state = profile.inventory()
    if pin and state == "installed" and profile.expected_digest is None:
        profile = replace(profile, expected_digest=pin)
    submit = run and state == "installed"
    results = {}
    for lane in ("repository", "website", "crm"):
        if lane == "repository" and image is None:
            receipt = {"suite": "repository-model", "status": "BLOCKED", "executed": False,
                       "blockers": ["preinstalled_execution_image_unselected"]}
        elif lane == "repository":
            receipt = accept_repository_model.measure(image, submit, profile)
        elif lane == "website":
            receipt = accept_website.measure(image, submit, 1, profile)
        else:
            receipt = accept_managed_crm.measure(
                enabled=submit, attempts=1, cli=cli, artifacts=output / "crm.artifacts",
                output=output / "crm.json", profile=profile, preflight=not submit,
            )
        write_receipt(output / (lane + ".json"), receipt)
        results[lane] = receipt["status"]
        if results[lane] == "VERIFIED" and not matches_candidate(receipt, lane, start, profile, image):
            results[lane] = "FAILED"
        if not run and results[lane] == "BLOCKED" and receipt.get("blockers") in (
            ["inference_not_requested"], ["local_model_run_requires_opt_in"],
        ):
            results[lane] = "READY"
    end, end_dirty = revision()
    verified = submit and all(result == "VERIFIED" for result in results.values())
    overall = "VERIFIED" if verified else "BLOCKED"
    if not run and state == "installed" and all(result == "READY" for result in results.values()):
        overall = "READY"
    if overall in ("VERIFIED", "READY") and profile.inventory() != (pin, "installed"):
        overall = "FAILED"
    if "FAILED" in results.values() or end != start or dirty != end_dirty:
        overall = "FAILED"
    report = {
        "suite": "delivery-qualification", "version": 1, "status": overall, "mode": "live" if run else "preflight",
        "commit_sha": start, "end_commit_sha": end, "dirty_before": dirty, "dirty_after": end_dirty,
        "model": profile.model, "inventory": state, "digest": pin, "expected_digest": profile.expected_digest,
        "image_id": image, "lanes": results,
    }
    write_receipt(output / "summary.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="Fresh private result directory")
    parser.add_argument("--model", default=AcceptanceProfile().model)
    parser.add_argument("--endpoint", default=AcceptanceProfile().endpoint)
    parser.add_argument("--expected-digest")
    parser.add_argument("--image", help="Installed execution image ID for the website and repository gates")
    parser.add_argument("--cli", default="playwright-cli", help="Installed Playwright CLI for the CRM gate")
    parser.add_argument("--run-local-model", action="store_true", help="Submit the fixed local-model challenges")
    args = parser.parse_args()
    try:
        profile = AcceptanceProfile(args.model, args.endpoint, args.expected_digest)
        report = qualify(args.output, profile, image=args.image, cli=args.cli, run=args.run_local_model)
    except (ValueError, OSError) as exc:
        parser.exit(2, f"Cannot start delivery qualification: {exc}\n")
    print(report["status"], *(key + "=" + value for key, value in report["lanes"].items()))
    return {"VERIFIED": 0, "READY": 0, "FAILED": 1, "BLOCKED": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
