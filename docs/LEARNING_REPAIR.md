# Synthetic repair diagnostics

An adaptive study can ask a Worker to repair one Python pricing or scheduling rule. The Worker receives the broken module, its public contract, a fixed driver and sample orders. Its installed model returns one JSON file map under the 4,000-byte learning answer limit. The Coordinator freezes the case, the candidate strategy, the two private test inputs and the evaluator image in the study plan. This family contributes exploratory observations. The study uses separate confirmatory cohorts for strategy selection.

A database fence admits one grading operation for a lease across Coordinator processes. A later attempt remains separately reserved and can acquire its own grader fence after lease expiry.

## Enable the evaluator

An operator can enable family 12 on a dedicated Coordinator that already has a reviewed immutable Python image and a supported local Docker engine. Set `RELAY_LEARNING_ARTIFACT_IMAGE` to the full `sha256:` image ID in that Coordinator’s private environment. Set `RELAY_LEARNING_ARTIFACT_SOCKET` when the trusted local Unix socket differs from the broker default. Then enable adaptive learning for the project. Researchers can still run structured studies when that image is absent.

The scheduler probes the engine and image outside database transactions before admitting the artifact. It checks rootless Linux Docker or Docker Desktop on macOS, the default seccomp profile, cgroup v2 and support for CPU, memory, swap and PID limits. Each trial runs the existing broker’s checks again. A changed image or unavailable engine leaves an existing repair study waiting or yields an unmeasured evaluator result. Serverless Coordinators without a local enforcing engine can schedule structured diagnostics.

## Execution and receipts

The model supplies the single allowed module. The evaluator stages the frozen driver and one hidden input per fresh sandbox, compares the returned JSON to host-held expected values, and requires both trials to pass. The Python profile uses a read-only root filesystem, private tmpfs, an unprivileged user, a disabled network, one CPU, 512 MiB memory, 64 PIDs and bounded output. The model cannot select a command, image, resource limit or socket.

Each Coordinator process admits one repair grade at a time with a shared 12-second trial budget and bounded broker cleanup. The Worker reserves 20 seconds of the original task window for finish and continues renewing its lease during evaluation. Foreground claims can proceed during the probe or execution. The Coordinator checks the lease, model, worker hardware scope, immutable task and study again before committing the receipt. An operator cancellation during evaluation fences the write. Replaying a confirmed receipt returns the original result.

Receipts contain an image ID, submitted file-map SHA-256, behavioral check count, outcome, versioned Worker measurements, Coordinator timing and the reserved token count. The checks count is one for this family and covers both trials. A failed behavioral comparison, invalid submission, unavailable evaluator and expired evaluation have distinct outcomes. The Coordinator persists the receipt without source, answer keys or sandbox output.

## Validation

Run the repair tests through the disposable PostgreSQL harness with the repository virtual environment. The mandatory tests use synthetic sandbox observations. The image-gated test executes a corrected and an unchanged file against held-out orders using the configured enforcing engine.

```sh
.venv/bin/python -m scripts.cluster_test_database \
  .venv/bin/python -m unittest tests.test_learning_artifacts -v
```

To run only the real container gate after setting the image ID and optional socket, use the following command.

```sh
.venv/bin/python -m unittest tests.test_learning_artifacts.IsolatedRepairTests -v
```

See the [cluster learning guide](CONTINUOUS_LEARNING.md), [public family](../lab/dynamic/artifacts/software.py), [isolated verifier](../lab/dynamic/artifacts/verify.py) and [Coordinator adapter](../relay_cluster/learning_artifacts.py).
