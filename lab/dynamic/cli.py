"""Operator entry points for the Dynamic Evaluation Engine."""

import asyncio
from datetime import UTC, datetime
from pathlib import Path
import re

from lab.local_inventory import inspect_inventory, validate_inventory_target
from lab.propose import propose_improvements

from .adapters import MODES, LocalSolver
from .cohort import GENERATOR_VERSION, PROFILES, generate, normalize_seed
from .results import paired
from .runner import KIND, OFFLINE, Limits, evaluate, history_failures

SCHEDULES = {"dynamic-standard": "standard", "dynamic-deep": "deep"}


def add_commands(sub):
    dynamic = sub.add_parser("dynamic", help="Run or replay a bounded evaluation")
    dynamic.add_argument("--profile", choices=PROFILES, default="quick")
    dynamic.add_argument("--seed")
    dynamic.add_argument("--family", type=int, action="append", default=[])
    dynamic.add_argument("--changed", action="append", default=[], metavar="REPOSITORY_PATH")
    dynamic.add_argument("--model", help="Exact installed model name")
    dynamic.add_argument("--model-url", default="http://127.0.0.1:11434/v1")
    dynamic.add_argument("--mode", choices=MODES, default="model")
    dynamic.add_argument("--strategy", metavar="PROPOSAL_ID", help="Use a recorded candidate in dynamic mode")
    dynamic.add_argument("--seconds", type=int, default=120)
    dynamic.add_argument("--case-seconds", type=int, default=25)
    dynamic.add_argument("--tokens", type=int, default=72_000)
    dynamic.add_argument("--case-tokens", type=int, default=12_000)
    dynamic.add_argument("--parallel", type=int, default=1)
    dynamic.add_argument("--pause-after", type=int, metavar="CASES")
    dynamic.add_argument("--resume", metavar="RUN_ID")
    dynamic.add_argument("--replay", metavar="RUN_ID", help="Reuse an exact prior queue with the selected configuration")
    dynamic.add_argument("--gpu", action="store_true")
    dynamic.add_argument("--export", type=Path, help="Refresh the administrator dashboard projection")
    dynamic.add_argument("--engine", choices=("docker", "podman"), default="docker")
    dynamic.add_argument("--image", help="Approved preinstalled immutable OCI image for artifact checking")
    export = sub.add_parser("dynamic-export", help="Export sanitized dashboard data")
    export.add_argument("destination", type=Path)
    compare = sub.add_parser("dynamic-compare", help="Compare paired evaluations")
    compare.add_argument("before")
    compare.add_argument("after")
    compare.add_argument("--fresh-before", help="Baseline run on a separately generated queue")
    compare.add_argument("--fresh-after", help="Candidate run on that same fresh queue")
    candidate = sub.add_parser("dynamic-strategy-propose", help="Record a constrained experimental strategy")
    source = candidate.add_mutually_exclusive_group(required=True)
    source.add_argument("--candidate", type=Path, help="JSON document with hypothesis and settings")
    source.add_argument("--from-run", help="Diagnose recurring signals from a completed evaluation")
    candidate.add_argument("--adviser-model", help="Use an exact installed local model with --from-run")
    candidate.add_argument("--model-url", default="http://127.0.0.1:11434/v1")
    trial = sub.add_parser("dynamic-strategy-run", help="Run a preregistered paired strategy experiment")
    trial.add_argument("proposal")
    trial.add_argument("--baseline", choices=MODES, default="auto")
    trial.add_argument("--profile", choices=("quick", "standard", "deep"), default="quick")
    trial.add_argument("--model", required=True, help="Exact installed model for both variants")
    trial.add_argument("--model-url", default="http://127.0.0.1:11434/v1")
    trial.add_argument("--seed", help="Record a reproduction seed before either variant runs")
    trial.add_argument("--seconds", type=int, default=120, help="Deadline per evaluation arm")
    trial.add_argument("--case-seconds", type=int, default=25)
    trial.add_argument("--tokens", type=int, default=72_000, help="Token ceiling per evaluation arm")
    trial.add_argument("--case-tokens", type=int, default=12_000)
    trial.add_argument("--gpu", action="store_true")
    trial.add_argument("--engine", choices=("docker", "podman"), default="docker")
    trial.add_argument("--image", help="Preinstalled immutable OCI image to include artifact cases")
    diagnosis = sub.add_parser("dynamic-diagnose", help="Show reproduction commands and existing lab proposals")
    diagnosis.add_argument("run")
    for command in ("dynamic-holdout-packet", "dynamic-holdout-grade"):
        protected = sub.add_parser(command, help="Exchange a public packet and score on the separate evaluator")
        protected.add_argument("manifest", type=Path)
        protected.add_argument("--commitment", required=True)
        if command.endswith("-grade"):
            protected.add_argument("submission", type=Path)
            protected.add_argument("--challenger", type=Path, help="Grade a second submission under the same commitment")
    from .live import PROJECTS
    start = sub.add_parser("dynamic-live-open", help="Capture release evidence before a public research test")
    start.add_argument("project", choices=PROJECTS)
    finish = sub.add_parser("dynamic-live-grade", help="Recheck evidence and independently score a submission")
    finish.add_argument("run")
    finish.add_argument("submission", type=Path)
    for live in (start, finish):
        live.add_argument("--allow-public-sources", action="store_true", required=True)


def _complete(ledger, run):
    record = ledger.inspect(run)
    result = record["result"]
    if record["kind"] != KIND or record["status"] != "completed" or not result or result["state"] != "finished":
        raise ValueError("Use a completed dynamic evaluation")
    return result


async def dispatch(ledger, args):
    if args.command == "dynamic-strategy-propose":
        from .protected import _read
        from .strategy import propose
        return await propose(ledger, candidate=_read(args.candidate) if args.candidate else None,
                             from_run=args.from_run, model=args.adviser_model, model_url=args.model_url)
    if args.command == "dynamic-strategy-run":
        from .strategy import blocked_preflight, experiment
        validate_inventory_target(args.model_url, (args.model,))
        artifact, reason = await _artifact_adapter(args.image, args.engine)
        if reason:
            return blocked_preflight(ledger, proposal_id=args.proposal, baseline=args.baseline,
                                     model=args.model, reason=reason)
        limits = Limits(args.seconds, args.case_seconds, args.tokens, args.case_tokens)
        return await experiment(ledger, proposal_id=args.proposal, baseline=args.baseline, profile=args.profile,
                                model=args.model, model_url=args.model_url, limits=limits, seed=args.seed, gpu=args.gpu,
                                artifact=artifact, constraints=_constraints(args.image, args.engine))
    if args.command == "dynamic-export":
        from .dashboard import export
        return export(ledger, args.destination)
    if args.command == "dynamic-diagnose":
        report = _complete(ledger, args.run)
        return {"run_id": args.run, "seed": report["inputs"]["seed"],
                "failures": [{"id": row["id"], "family": row["family"], "reason": row["reason"],
                              "dimensions": row["dimensions"]} for row in report["rows"] if row["outcome"] != "pass"],
                "diagnostics": report["diagnostics"],
                "proposals": propose_improvements(report["diagnostics"]) if report["diagnostics"] else []}
    if args.command == "dynamic-compare":
        before, after = _complete(ledger, args.before), _complete(ledger, args.after)
        result = paired(before, after)
        if bool(args.fresh_before) != bool(args.fresh_after):
            raise ValueError("Provide both runs of the fresh comparison")
        if args.fresh_before:
            fresh_before = _complete(ledger, args.fresh_before)
            fresh_after = _complete(ledger, args.fresh_after)
            for anchor, fresh in ((before, fresh_before), (after, fresh_after)):
                first, second = anchor["inputs"], fresh["inputs"]
                keys = ("config", "revision", "budget", "constraints", "generator", "evaluator", "evidence")
                if (any(first[key] != second[key] for key in keys) or first["seed"] == second["seed"]
                        or set(first["case_hashes"]) & set(second["case_hashes"])):
                    raise ValueError("Fresh comparisons require the same contestants and a disjoint case queue")
            result["fresh"] = paired(fresh_before, fresh_after)
        return result
    if args.command.startswith("dynamic-holdout-"):
        from .protected import load_manifest, packet, score_packet
        cases = load_manifest(args.manifest, args.commitment)
        if args.command.endswith("-packet"):
            return packet(cases)
        commitment = args.commitment
        if ledger.db.execute("SELECT 1 FROM runs WHERE kind='protected-evaluation' AND json_extract(inputs,'$.commitment')=?",
                             (commitment,)).fetchone():
            raise ValueError("Protected cohort already scored on this evaluator")
        result = score_packet(cases, args.submission, args.challenger)
        run = ledger.begin("protected-evaluation", inputs={"commitment": commitment})
        ledger.finish(run, result)
        return {**result, "run_id": run}
    if args.command.startswith("dynamic-live-"):
        from .live import capture, finish_question, open_question, pending_question
        if args.command.endswith("-open"):
            return open_question(ledger, args.project, await capture(args.project))
        from .protected import _read
        from .cohort import canonical
        info = pending_question(ledger, args.run)
        submission = canonical(_read(args.submission))
        return finish_question(ledger, args.run, await capture(info["inputs"]["project"]), submission)
    return await run_dynamic(ledger, args)


def _constraints(image, engine):
    return {"external_spend_usd": 0, "public_network": False, "artifact_image": image,
            "artifact_engine": engine if image else None}


async def _artifact_adapter(image, engine):
    if not image:
        return None, None
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
        raise ValueError("Artifact execution requires an immutable image ID")
    from execution.sandbox import ContainerSandbox, SandboxError
    from .artifacts.verify import artifact_adapter
    sandbox = ContainerSandbox(image=image, engine=engine, profile="web")
    try:
        await asyncio.to_thread(sandbox.check_available)
    except SandboxError:
        return None, "artifact_sandbox_unavailable"
    return artifact_adapter(sandbox), None


async def run_dynamic(ledger, args):
    if args.resume and args.replay:
        raise ValueError("Choose resume or replay")
    if args.strategy and (not args.model or args.mode != "dynamic"):
        raise ValueError("A strategy candidate requires an installed model and dynamic mode")
    from_run = args.resume or args.replay
    selection = None
    profile, seed = args.profile, args.seed
    if from_run:
        original = ledger.inspect(from_run)
        inputs = original["inputs"]
        if original["kind"] != KIND or inputs["generator"] != GENERATOR_VERSION:
            raise ValueError("The run uses a different generator")
        if args.seed or args.family or args.changed:
            raise ValueError("Resume and replay use the original seed, families and selection")
        profile, seed, selection = inputs["profile"], inputs["seed"], inputs["family_order"]
    seed = normalize_seed(seed)
    cases = generate(profile, seed, family_ids=args.family, changed_paths=args.changed,
                     failures=history_failures(ledger), selection=selection)
    unknown = args.image and not args.model or args.gpu and not args.model
    if unknown:
        raise ValueError("Hardware polling or artifact execution requires an explicit installed model")
    limits = Limits(args.seconds, args.case_seconds, args.tokens, args.case_tokens, args.parallel)
    config = {"mode": "controls"}
    unavailable = solve = identity_check = artifact = artifact_unavailable = None
    constraints = _constraints(args.image, args.engine)
    if args.model:
        validate_inventory_target(args.model_url, (args.model,))
        pins, reason = await asyncio.to_thread(inspect_inventory, args.model_url, (args.model,))
        config = {"mode": args.mode, "model": args.model, "digest": pins.get(args.model)}
        strategy = None
        if args.strategy:
            from strategy_contract import DynamicStrategy
            from .strategy import load_proposal
            strategy = DynamicStrategy.from_data(load_proposal(ledger, args.strategy)["settings"])
            config["strategy"] = strategy.as_data()
            config["proposal_id"] = args.strategy
        if not pins:
            unavailable = reason
        else:
            solve = LocalSolver(args.model, args.model_url, args.mode, limits, strategy=strategy)
            async def identity_check():
                current, _ = await asyncio.to_thread(inspect_inventory, args.model_url, (args.model,))
                return current == pins
            artifact, artifact_unavailable = await _artifact_adapter(args.image, args.engine)
    if args.model and not solve:
        async def solve(task, budget):
            raise AssertionError("Missing local inventory must block before dispatch")
    report = await evaluate(ledger, cases, profile=profile, seed=seed, limits=limits, config=config, solve=solve,
                            artifact=artifact, artifact_unavailable=artifact_unavailable, unavailable=unavailable, evidence="local_model" if args.model else OFFLINE,
                            resume=args.resume, pause_after=args.pause_after, gpu=args.gpu, constraints=constraints,
                            identity_check=identity_check)
    report["proposals"] = propose_improvements(report["diagnostics"]) if report["diagnostics"] else []
    if args.export:
        from .dashboard import export
        export(ledger, args.export)
    return report


async def scheduled(ledger, profile, request):
    if not request:
        raise PermissionError("A reviewed automation dispatch is required")
    date = datetime.fromisoformat(request["issued_at"]).astimezone(UTC)
    period = (date.date().isoformat() if profile == "dynamic-standard"
              else "%s-W%02d" % date.isocalendar()[:2])
    slot = f"{profile}:{period}"
    if ledger.db.execute("SELECT 1 FROM runs WHERE kind=? AND json_extract(inputs,'$.scheduled_slot')=?",
                         (KIND, slot)).fetchone():
        ledger.reject(request["id"], "scheduled_slot_already_run")
        return {"state": "skipped", "reason": "scheduled_slot_already_run"}
    seed = normalize_seed()
    size = SCHEDULES[profile]
    caps = Limits(seconds=20, case_seconds=3, tokens=1, case_tokens=1)
    return await evaluate(ledger, generate(size, seed), profile=size, seed=seed, limits=caps,
                          config={"mode": "controls"}, request=request["id"], scheduled_slot=slot)
