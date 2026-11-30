# Verification

## Offline regression

Run from the release checkout after setup.

```sh
.venv/bin/python -m pip check
.venv/bin/python -m unittest discover -s tests -v
docker compose --profile cpu --profile gpu config --quiet
```

The suite uses temporary data and injected HTTP transports. It requires no network, running model server, GPU or paid key. The manual GitHub Actions workflow runs the same Python suite and validates the Compose configuration on Ubuntu. It has not run on a remote repository.

| Coverage | Test modules |
|---|---|
| Scoped role routing, provider errors, fallbacks, time/token/cost budgets, simultaneous reservations | test_models, test_external |
| Fan-out, parent/child evidence, multiline task division, follow-ups, output repair, cancellation, backpressure and restart | test_engine, test_api |
| Scoped retrieval, knowledge changes, workspace access, traversal, links, special files, expiry, changed files and replay | test_memory, test_tools, test_api |
| Project-bound history cursors, export, confirmed terminal deletion and audit | test_history |
| Operator recipes, local CLI triggers and viewer restrictions | test_recipes |
| Manifest/SQLite validation, stopped service, fresh target, UTF-8 workspace and failed restores | test_archive |
| Model quality scoring, parallel loads, local-only endpoints and unavailable telemetry | test_benchmark |
| Bootstrap permissions and preservation of existing credentials | test_setup |

## Installed-service smoke

Start Relay with Mock, default routing and no fallback. The smoke creates a separate synthetic project in that instance and returns a task ID. It checks viewer denial and expects two workers, a depth-two delegate and manager consolidation.

```sh
.venv/bin/python -m scripts.smoke
# Restart the same installation, then substitute the ID it printed.
.venv/bin/python -m scripts.smoke --verify-task TASK_ID
```

Supply --port for a different loopback port. The smoke reads credentials locally from the environment or .env. Repeat the archive restore drill in DEPLOYMENT.md on separate storage before cutover.

## Live acceptance on the development machine

- Chrome exercised Hebrew login, shared document creation, task submission, live progress, completed hierarchy, task recipe creation, operations and English navigation. A 390-pixel viewport fit without horizontal scrolling. The README screenshot uses synthetic data.
- Docker built the pinned app image, admitted a connection on the host's loopback port, passed the deployment smoke and retained the same completed task ID and result after container replacement. A separate pair of named volumes exercised the documented offline migration and non-root ownership. An initial internal-only app network prevented host access; the app now also uses a dedicated console bridge.
- The default path ran using Mock on CPU. Separate local Qwen 7B native tests used the existing on-disk weights with Metal acceleration. The four-role smoke used four real calls, 1,574 provider tokens and zero provider cost in 10.19 seconds.
- Direct and end-to-end benchmarks each exercised the same four public fixtures at concurrency one and two. The final run yielded 8/8 exact direct answers and 5/8 exact manager summaries. Four test questions cannot establish general model quality. Earlier end-to-end results differed; raw successes and timing details are in HARDWARE_REQUIREMENTS.md.
- External costs/approvals were exercised only with an injected transport. Hardware-specific NVIDIA execution, the target server and tailnet reachability require deployment-side validation.

```sh
.venv/bin/python -m scripts.benchmark --provider mock --mode tasks --parallel 1,2
.venv/bin/python -m scripts.benchmark --provider local --model qwen2.5:7b --mode model --parallel 1,2
.venv/bin/python -m scripts.benchmark --provider local --model qwen2.5:7b --mode tasks --parallel 1,2
```

Run the local benchmarks on the machine hosting the model. On NVIDIA hardware add --gpu for utilization and VRAM samples. For comparing candidates, record quantization, context, model digest, runtime and drivers, then evaluate representative Hebrew/English work with a human-scored rubric.
