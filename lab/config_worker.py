"""Run either generation on visible cases or independent grading of frozen configuration data."""

import json
import math
import resource
import signal
import sys
import time


# Report an unavailable kernel boundary separately from a failing experiment.
LIMIT_UNAVAILABLE = 78


def main():
    mode, allowance = sys.argv[1:]
    cpu = float(allowance)
    if mode not in ("generate", "grade") or not 0 < cpu <= 60:
        raise ValueError("Invalid trial limits")
    resource.setrlimit(resource.RLIMIT_CPU, (math.ceil(cpu), math.ceil(cpu)))
    # Darwin aliases RLIMIT_AS to the resident-set limit. Even a successful
    # setrlimit there would not enforce the required virtual address-space cap.
    if sys.platform == "darwin":
        return LIMIT_UNAVAILABLE
    try:
        resource.setrlimit(resource.RLIMIT_AS, (512 << 20, 512 << 20))
    except (AttributeError, ValueError, OSError):
        return LIMIT_UNAVAILABLE
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    remaining = cpu - time.process_time()
    if remaining <= 0:
        raise TimeoutError("Trial CPU allowance expired")
    signal.setitimer(signal.ITIMER_PROF, remaining)
    raw = sys.stdin.buffer.read(1_500_001)
    if len(raw) > 1_500_000:
        raise ValueError("Trial input too large")
    job = json.loads(raw)
    if mode == "generate":
        from .config_experiments import hypothesize, propose, reproduce

        families = job["families"]
        if set(job) != {"families"} or families not in (["workflow"], ["routing"], ["workflow", "routing"]):
            raise ValueError("Invalid generation input")
        results = []
        for family in families:
            visible = reproduce(family)
            trial = {"family": family, "reproduction": visible}
            if visible["stable"] and visible["metrics"]["reproduced_failures"]:
                trial["hypothesis"] = hypothesize(family, visible)
                config = propose(family, visible)
                if config is not None:
                    trial["config"] = config
            results.append(trial)
    else:
        from .config_experiments import evaluate_config
        from orchestration.improvement_policy import DEFAULT_CONFIG

        manifest = job["manifest"].encode()
        results = {family: evaluate_config(family, config, incumbent=DEFAULT_CONFIG, frozen_manifest=manifest)
                   for family, config in job["candidates"].items()}
    json.dump(results, sys.stdout, allow_nan=False)


if __name__ == "__main__":
    sys.exit(main())
