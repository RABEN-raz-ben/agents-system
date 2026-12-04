# Software engineering workbench

Relay's **Software engineering** conversation mode designs a candidate from the current request and the managed project's source. It asks a configured local model for a technical design, bounded source edits and browser checks. The broker builds and tests the candidate. When a check fails, the model can revise the source up to twice using the observed failure while the browser criteria stay fixed. A completed run includes command receipts, browser assertions, a screenshot and the verified project ZIP.

## Start the private runtime

Use a trusted host with rootless Podman or Docker on Linux, or Docker Desktop on macOS. The broker verifies cgroup v2 limits and uses a preinstalled image ID. The explicit image build below uses the pinned Python base and signed Debian packages. Run these commands only on a host where you authorize image provisioning.

```sh
relay_dir="$HOME/.relay-execution"
install -d -m 700 "$relay_dir"
docker build -t relay-execution:phase2 -f infrastructure/Execution.Dockerfile .
relay_image="$(docker image inspect --format '{{.Id}}' relay-execution:phase2)"
.venv/bin/python -m execution.broker --engine docker --image "$relay_image" \
  --socket "$relay_dir/relay.sock" --root "$relay_dir/state"
```

Start Relay in another terminal with the same owner, an installed local model already serving on a trusted private endpoint, and the configured broker socket. For the normal launcher, set the socket variable alongside the local model settings.

```sh
export RELAY_EXECUTION_SOCKET="$HOME/.relay-execution/relay.sock"
MODEL_PROVIDER=local MODEL_LOCAL_NAME=qwen2.5:7b ./scripts/start
```

Open **Conversations**, select a project, choose **Software engineering**, and describe the application, required interactions, and acceptance criteria. The plan includes design, implementation, verification and delivery. Select the completed run to open its local static preview or download the source and built outputs. Preview, ZIP and screenshot links work on the broker machine for 15 minutes. Download the ZIP if you need a longer-lived copy. Python and Node backend servers run for browser verification on private sandbox loopback. Their delivery contains source and browser evidence. Static previews use a separate loopback origin and an opaque iframe.

For a precise form check, write `fill #note with "Moss log", click #add, and expect "Moss log" in #entries`. To check persistence, add `navigate to / and expect "Moss log" in #entries`. Relay preserves this literal sequence when it freezes the browser plan.

The broker defaults to disabled. The production Compose application has no broker or engine socket mount. An absent runtime, wrong image, unavailable kernel limit, validation error or failed check prevents verified publication. Mock remains useful for the task desk and infrastructure tests. An engineering run requires a real local inference route with OpenAI-compatible JSON mode. Set the existing task token and deadline controls based on the models you have measured.

## Work with existing projects

The engineering source store is separate from Relay's legacy text workspace. Locally owned broker data contains bounded managed Git repositories and worktrees. You can import a bounded text snapshot into an empty project, inspect and edit it, compare a proposed patch, and commit reviewed changes. Source revisions use SHA-256. Candidate work is delivered separately from the managed project so it cannot overwrite owner edits. Follow-ups retain conversation context and inspect the current managed source. To work directly from an earlier download, import its reviewed source into a new empty project or use revision-bound writes to the current one.

All actions below use a bearer operator or administrator key against the Relay API. A project must exist before the broker will serve its actions.

| Operation | Arguments and behavior |
|---|---|
| `files.import` | `files` maps relative paths to UTF-8 source. Administrator confirmation. Empty primary project before Git initialization. |
| `files.list`, `files.read` | Optional `prefix`, or required `path`. Read returns text and the file digest. |
| `files.write`, `files.patch`, `files.diff` | Supply `path` and `expected_sha256`. A write uses `content` and null for create-only. A patch uses a unique exact `find` and `replace`. Prospective diff uses `content`. |
| `code.search`, `code.dependencies` | A literal `query` and `kind` of `text` or `symbol`. The dependency view parses Python and JavaScript manifests. |
| `git.status`, `git.diff`, `git.branch` | Local status, optional staged diff, branches. A named branch creation requires administrator confirmation. |
| `git.commit`, `git.worktree` | Local commit with `message` or new isolated worktree with `name`. Administrator confirmation. |
| `terminal.run` | An `argv` array of supported commands and optional exact `artifacts` paths to download. The broker supplies the runtime and limits. |
| `browser.check`, `artifact.export` | A typed `check` to exercise the managed project in Chromium, or export its source as a ZIP. Both accept optional `worktree`. |
| `dependency.fetch` | Exact `url` and `sha256` for a wheel on `files.pythonhosted.org`. Administrator confirmation. Cached wheels install without network or transitive resolution inside Python jobs. |

Send actions to `POST /api/projects/{project}/engineering/actions` with `{"operation":"...","arguments":{...}}`. For an administrator action, send the same body first to `POST /api/projects/{project}/engineering/approval`, review the project, operation and arguments, and include the returned `approval` in the action request. Changing any argument invalidates the confirmation. Broker storage supports optional named worktrees in file, code, Git and terminal actions. Git uses broker-created metadata and local operations. Delivery links and source snapshots stay local. Production deployment, public publication and remote Git operations are future capabilities that require separate approval policies.

The installed command profiles include Python scripts, unittest, compileall, JavaScript checks, npm test/build and offline install, ESLint, and TypeScript checks. Container network stays disabled. The only optional public package transfer goes through the owner-approved wheel fetcher, which restricts the exact HTTPS host, rejects redirects, limits each of up to four wheels to 1 MiB, and checks the pinned digest before publication. Source and wheels share a 4 MiB staged snapshot limit. The managed source format excludes credential paths, unsafe paths, Git metadata, symlinks, binary source and common caches. Keep production data and keys outside the managed source tree.

## Acceptance

With the execution image and Ollama already available, run the actual HTTP to broker to Chromium path. Each command creates isolated synthetic data and saves evidence under the ignored output directory.

```sh
.venv/bin/python -m scripts.accept_engineering --image "$relay_image" \
  --model qwen2.5:7b --sample static --output output/engineering/static-checked
.venv/bin/python -m scripts.accept_engineering --image "$relay_image" \
  --model qwen2.5:7b --sample sqlite --output output/engineering/sqlite-verified
```

The static scenario requires a real offline npm build, runs Chromium at mobile and desktop widths, and loads the published preview and ZIP. The SQLite scenario runs a Python server as a separate UID from Chromium, adds a record through the UI and checks for it after navigating back. The harness independently repeats browser checks against the bytes it downloaded. The runner uses the preinstalled model through a private endpoint, defaulting to loopback port 21583. [Acceptance results](../STATUS.md)

## Engineering skill evidence

Website design loads the release-pinned browser-qa instructions. The engineering run uses its existing isolated browser to evaluate the frozen journey at mobile and desktop widths. Supported assertions include exact visible text, form labels and computed document direction. Browser receipts include counts of console errors, uncaught exceptions, failed requests and HTTP errors when the installed driver reports them. A count may include a purposely rejected request. Inspect it alongside the actions and acceptance criteria. The screenshot is linked to the broker-verified source digest.

When a recognized edit request follows a completed website delivery in the same conversation, the designer receives the previous verified design and source manifest. Implementation starts from the prior verified edits. Relay preserves files omitted from the next edit, verifies the full candidate again and records the preceding run and source revision. A changed managed source or dependency base blocks continuation. Operator-managed files remain separate from the downloadable candidate.

For a local Git handoff, use **Conversations → Engineering consultation → git-delivery**, select paths in a broker-managed Git workspace and describe the change. The project Engineering API accepts the same request as `git.prepare` with `{"paths":["src/example.py"]}`. Review the branch, HEAD, diff and file digests. Preparation performs no staging, commit or network action. A fresh branch or changed selected files require a fresh review. Run applicable project checks before committing.

To commit only this selection, send `git.commit` with a single-line `message` and the exact returned `review` to the existing administrator approval and action endpoints. Unrelated staged changes stay in the index. Selected paths with staged work, unsupported deletions, transient artifacts and common credential markers require manual review. The marker check covers recognizable formats only. Existing GitHub publication and reconciliation are separate approved operations.
