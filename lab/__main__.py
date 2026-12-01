"""Run a separate, operator-owned Relay laboratory with fixed permissions."""

import argparse
import asyncio
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import sys
import time

from automation.lab_intents import LabOutbox, PROFILES
from automation.triggers import instant
from execution.sandbox import ContainerSandbox

from .maintenance import MAINTENANCE_SOURCES, source_catalog
from .pipeline import monitor, run_controls, run_model_comparison, run_pilot
from .release import apply_reviewed_install, review_install
from .reviews import export_reviews
from .state import LabLedger
from .workspace import CandidateWorkspace


def emit(value):
    print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), flush=True)


def software_options(parser):
    parser.add_argument("--repository", type=Path)
    parser.add_argument("--base", help="Full locally reviewed Git commit")
    parser.add_argument("--image", help="Immutable preinstalled execution image ID")
    parser.add_argument("--timeout", type=int, choices=range(1, 46), default=25, metavar="SECONDS")
    parser.add_argument("--rehearse-state", type=Path, help="Optional stopped database to rehearse on disposable copies")
    parser.add_argument("--release-version")
    parser.add_argument("--critic-model", help="Already installed local model for a bounded hypothesis critique")
    parser.add_argument("--model-url", default="http://127.0.0.1:11434/v1")


def model_options(parser):
    parser.add_argument("--model", help="Already installed model for the champion")
    parser.add_argument("--challenger-model", help="Already installed model for the challenger")
    parser.add_argument("--prompt", choices=("grounded", "compact"), default="grounded")
    parser.add_argument("--challenger-prompt", choices=("grounded", "compact"))
    parser.add_argument("--agent-profile", choices=("general", "evidence_reviewer"), default="general")
    parser.add_argument("--challenger-agent-profile", choices=("general", "evidence_reviewer"))
    parser.add_argument("--max-tokens", type=int, default=12_000)
    parser.add_argument("--model-timeout", type=int, default=60)
    parser.add_argument("--gpu", action="store_true", help="Sample supported NVIDIA telemetry when available")


def source_options(parser):
    parser.add_argument("--allow-source", action="append", choices=sorted(MAINTENANCE_SOURCES), default=[])


def _require_config(args, profile):
    if profile == "improvement":
        if not args.repository or not args.base or not args.image:
            raise ValueError("Approve an exact repository, full base commit and preinstalled execution image")
        if bool(args.rehearse_state) != bool(args.release_version):
            raise ValueError("Give the stopped rehearsal state and a release version together")
    if profile == "model-evaluation" and not args.model:
        raise ValueError("Choose an already installed local model for evaluation")


async def execute(ledger, args, profile, request=None):
    _require_config(args, profile)
    if profile == "improvement":
        workspace = CandidateWorkspace(args.repository, args.base, ledger.home / "worktrees")
        sandbox = ContainerSandbox(image=args.image)
        critic = ({"model": args.critic_model, "model_url": args.model_url, "max_tokens": 3500, "timeout": 25}
                  if args.critic_model else None)
        return await run_pilot(ledger, workspace, sandbox, dataset_path=args.dataset, request=request, critic=critic,
                               timeout=args.timeout, rehearsal_state=args.rehearse_state, version=args.release_version,
                               maintenance_sources=args.allow_source)
    if profile == "code-quality":
        return await run_controls(ledger, dataset_path=args.dataset, request=request)
    if profile == "model-evaluation":
        configs = [{"model": args.model, "prompt": args.prompt, "agent_profile": args.agent_profile}]
        if args.challenger_model or args.challenger_prompt or args.challenger_agent_profile:
            configs.append({"model": args.challenger_model or args.model, "prompt": args.challenger_prompt or args.prompt,
                            "agent_profile": args.challenger_agent_profile or args.agent_profile})
        return await run_model_comparison(ledger, configs, dataset_path=args.dataset, request=request,
                                          allowed_models=tuple({row["model"] for row in configs}), url=args.model_url,
                                          max_tokens=args.max_tokens, timeout=args.model_timeout, gpu=args.gpu)
    return await monitor(ledger, profile, args.allow_source, request=request)


def _work_once(args):
    outbox = LabOutbox(args.outbox)
    with LabLedger(args.home) as ledger:
        for item in outbox.read():
            if item["profile"] not in args.profile:
                continue
            ledger.queue(item)
            outbox.acknowledge(item)
        envelope = ledger.take(args.profile)
        if envelope is None:
            return None
        try:
            current = datetime.now(UTC)
            if not current - timedelta(days=1) <= instant(envelope["issued_at"]) <= current + timedelta(minutes=5):
                raise ValueError("The automation request expired or is ahead of the clock")
            return asyncio.run(execute(ledger, args, envelope["profile"], envelope))
        except Exception as error:
            ledger.reject(envelope["id"], type(error).__name__)
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, required=True, help="Owner-only separate laboratory storage")
    sub = parser.add_subparsers(dest="command", required=True)
    pilot = sub.add_parser("pilot", help="Run a controlled software improvement experiment")
    software_options(pilot)
    source_options(pilot)
    pilot.add_argument("--dataset", type=Path, help="Optional owner-reviewed evaluation fixture")
    models = sub.add_parser("evaluate", help="Compare approved installed models or prompt profiles")
    models.add_argument("--model-url", default="http://127.0.0.1:11434/v1")
    model_options(models)
    models.add_argument("--dataset", type=Path)
    maintenance = sub.add_parser("monitor", help="Collect metadata from explicitly approved public feeds")
    maintenance.add_argument("--profile", choices=("model-discovery", "dependency-advisories"), required=True)
    source_options(maintenance)
    sub.add_parser("sources", help="List fixed metadata destinations without contacting them")
    controls = sub.add_parser("controls", help="Run the trusted independent regression and security probes")
    controls.add_argument("--dataset", type=Path)
    worker = sub.add_parser("worker", help="Consume approved local automation requests in a separate process")
    worker.add_argument("--outbox", type=Path, required=True)
    worker.add_argument("--profile", action="append", choices=sorted(PROFILES), required=True)
    worker.add_argument("--once", action="store_true")
    worker.add_argument("--poll", type=int, choices=range(3, 61), default=15)
    worker.add_argument("--dataset", type=Path)
    software_options(worker)
    model_options(worker)
    source_options(worker)
    status = sub.add_parser("status", help="Inspect local experiment evidence or recent history")
    status.add_argument("--run")
    status.add_argument("--requests", action="store_true")
    status.add_argument("--learnings", action="store_true")
    status.add_argument("--champions", action="store_true")
    export = sub.add_parser("export-reviews", help="Publish a read-only review summary for the operator console")
    export.add_argument("destination", type=Path)
    for name in ("review-install", "install"):
        release = sub.add_parser(name, help="Review or materialize an exact release into a fresh destination")
        release.add_argument("release", type=Path)
        release.add_argument("destination", type=Path)
        release.add_argument("--rollback", action="store_true")
        if name == "install":
            release.add_argument("--approval", required=True)
    args = parser.parse_args()
    try:
        if args.command == "sources":
            emit(source_catalog())
        elif args.command == "review-install":
            emit(review_install(args.release, args.destination, rollback=args.rollback))
        elif args.command == "install":
            emit(apply_reviewed_install(args.release, args.destination, approval=args.approval, rollback=args.rollback))
        elif args.command == "worker":
            for profile in args.profile:
                _require_config(args, profile)
            while True:
                try:
                    outcome = _work_once(args)
                    if outcome is not None or args.once:
                        emit(outcome)
                except (OSError, KeyError, RuntimeError, ValueError) as error:
                    if args.once:
                        raise
                    print("Lab worker attempt failed: " + type(error).__name__, file=sys.stderr, flush=True)
                if args.once:
                    break
                time.sleep(args.poll)
        else:
            with LabLedger(args.home) as ledger:
                if args.command == "status":
                    result = (ledger.inspect(args.run) if args.run else ledger.request_history() if args.requests
                              else ledger.learning_history() if args.learnings else ledger.champions() if args.champions
                              else ledger.history())
                elif args.command == "export-reviews":
                    result = export_reviews(ledger, args.destination)
                else:
                    profile = {"pilot": "improvement", "evaluate": "model-evaluation", "controls": "code-quality"}
                    result = asyncio.run(execute(ledger, args, args.profile if args.command == "monitor"
                                                 else profile[args.command]))
                emit(result)
    except (OSError, KeyError, RuntimeError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
