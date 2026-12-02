# Managed development environments

## Phase 10 acceptance criteria

The Cloud checkout began at the unpublished Phase 9 checkpoint `cadef04db4e1f72f68de149f015ff2046fdd0b83`. Upstream main was `dc4030bf1096e1937d38265b3459c8677d877716`. All 360 existing offline tests passed before the change. Codex implements the adapters and public fixtures. The trusted harness evaluates outputs. No model inference is needed to qualify a package workflow.

| Capability | Observable gate |
|---|---|
| Detection and policy | Identify the Bottle full stack, Python, JavaScript, TypeScript, Node and static web fixtures from managed source. Report unsupported manifests/frameworks and deny an unregistered operation without executing project configuration. |
| Resolution and authorization | Match exact requirements and a complete hash-locked package set against trusted application policy. Reject alternate registries, ranges, conflicting identities and invalid hashes. Show the registry file and digest before an administrator approves the exact project and revisions. |
| Cache and reproducibility | Revalidate cached content by digest, isolate project grants, survive a lost or interrupted download, and refuse corrupted bytes. Two independent clean builds of the same reviewed environment must produce the same artifact bytes. |
| Full-stack build and serve | Acquire the approved Bottle wheel, install it offline in a network-disabled enforcing OCI runtime, build and test Python and JavaScript, and have Chromium observe the frontend render a value obtained from the backend API. Grade the downloaded ZIP independently. |
| Resources and cleanup | Run only adapter-provided commands under the pinned image's existing isolation limits. Cancel or fail an install or command, reclaim the temporary environment and leave managed source intact. Missing enforcement blocks live execution. |

Read the [checkpoint](NEXT_ITERATION_STATUS.md) for results and the [testing guide](../TESTING.md) for Cloud reproduction commands.

## Use a managed project

Open **Conversations → Development environment → Inspect environment**. The operator sees the detected languages, framework, available operations, immutable image, lock and source revision. In the Bottle profile, place the Python service in root `app.py`, use root `index.html` and browser JavaScript, and provide the supported unittest layout. The server should bind to the loopback host and port supplied by Relay. The public example and its two application tests are in [the acceptance harness](../scripts/accept_development.py).

For Bottle 0.13.4, place `bottle==0.13.4` in root `requirements.txt`. Put the following line in root `requirements.lock`.

```text
bottle==0.13.4 --hash=sha256:045684fbd2764eac9cdeb824861d1551d113e8b683d8d26e296898d3dd99a12e
```

The administrator selects **Review dependency acquisition**, inspects the URL, wheel filename, version, byte size, digest, project revision and lock, then confirms. The finite one-use grant authorizes that acquisition. Later jobs in this project can reuse the verified bytes for the same lock. A source edit requires a fresh run request. A changed lock, project or trusted profile can require fresh acquisition approval. The repository agent can record a request for the operator and stop at that boundary. The private broker alone owns network acquisition.

For API clients, use the existing project engineering actions endpoint. `environment.inspect` takes an empty argument object. Submit the returned `revision` and `lock_id` to the engineering approval endpoint with operation `environment.acquire`, then send the exact approved action and challenge to the actions endpoint. `environment.run` takes the same two pins plus a named `action`. For `serve`, optional `expect_text` asserts a visible value on the page. A changed revision returns a conflict. A missing or altered grant prevents the build. Get fresh inspection results after either condition.

## Supported profiles

| Profile | Registered operations and scope |
|---|---|
| Bottle full stack | Build checks Python, browser JS and HTML and creates a deterministic source ZIP. Test runs discovered unittest and applicable Node tests. Lint uses trusted image tools. Serve starts the backend and checks its page in an isolated Chromium job at two viewport widths. |
| Python | Compile, static lint and conventional unittest discovery when tests exist. Locked third-party dependencies must match the reviewed catalog. |
| JavaScript and Node | Syntax checking, fixed lint and Node's built-in test runner for supported test files. Managed package installation and arbitrary package scripts are outside this profile. |
| TypeScript | Type-check under the supported configuration, using the pinned image compiler. JavaScript tests and lint depend on detected inputs. The build produces a source distribution. |
| Static web | Check HTML and JavaScript, lint applicable scripts and run an isolated static server/browser check. |

Inspection names recognized but unsupported frameworks, competing source roots, custom dependency managers, external package/configuration sources and unsupported lock formats. Only operations present in the detected plan can run. The sandbox allocates fresh temporary environments per command, bounds runtime, memory, PIDs and output, disables networking and cleans up on failure. The development server lives for the browser check. Build downloads use the existing expiring loopback delivery facility.

## Extending the policy

Add a trusted adapter in `execution/development_profiles.py` with bounded evidence for detection, fixed argv and any fixed server kind and entry. Extend the sandbox's development-only command policy independently when needed. Register a package in `execution/development_lock.py` only after reviewing its HTTPS distribution, exact version, wheel filename, size, SHA-256 and exact dependency closure. The initial catalog contains the pure-Python Bottle wheel. Editable installs, source distributions, project-specified registries and unconstrained resolution are unsupported. Add acceptance cases for an allowed operation, invalid inputs and recovery. Project files, model decisions and dependency metadata cannot register adapters.

The cache stores up to four wheels of 1 MiB each per lock, with a per-project content quota of 16 MiB and up to 64 approved manifests. Transfers verify every byte before activating the lock. A missing or unapproved package needs a reviewed catalog/lock change. An integrity mismatch needs an operator to inspect the cache and the original approved artifact. Re-read the plan before retrying. Raw installer logs and project output stay out of dependency receipts. A trusted installer failure gets a separate diagnostic from a failing application command.

The trusted broker can be started with `--registry-proxy` and an explicitly selected credential-free proxy endpoint. This applies solely to approved registry requests and retains TLS verification. The runtime gets the immutable image and exact authorized wheel bytes. Keep secrets and private evaluation material outside imported source. The broker checks paths and the sandbox clears ambient configuration. Neither can infer that a secret has been pasted into an ordinary Python file.

The primary scale limits are fresh container startup and installation per command, serialized project operations, repeated hashing of bounded snapshots and per-project cache retention. Measure queue wait, cold and warm build time, installation time, bytes retained and cleanup after cancellation on the qualifying Cloud engine before extending the catalog.

## Run a repository repair with frozen Node tests

In a project conversation, choose **Repository engineering** to work on an existing ES module. Keep its original tests in the imported project. The broker recognizes `*.test.mjs` and `*.test.js` files in the source tree or under `test/` and `tests/`. A project using `.js` files must declare `"type":"module"` in its root `package.json`. The supported package test command is `node --test`. A custom test script or lifecycle hook needs its own reviewed runner. The existing development environment screen continues to offer its separate build, lint and preview actions.

The editable profile supports `.js`, `.mjs` and `.ts` modules containing named functions, local named ES imports, immutable local values, arithmetic, comparisons, conditionals, arrays and selected string operations. Public tests use `node:test`, `node:assert/strict` and named imports from the application. For example, a `tests/pricing.test.mjs` file can import `charge` from `../pricing.js` and call `test('quantity', () => assert.equal(charge(15, 2), 30))`. TypeScript sources use the JavaScript suffix for these imports. Type checking uses the execution image's compiler, strict ES2020 settings and a bounded set of local sources. Projects with custom transforms, package resolution, CommonJS, unsupported test discovery, plugins or lifecycle scripts require a separate profile.

The host selects an inventory of up to 64 source modules and 24 sealed test modules. Only the immutable OCI driver parses the source AST, checks local imports and types, and prepares the isolated test directory. It counts the declared cases before invoking the image's real Node test runner. Every accepted test must execute an assertion, the exact case identities must match the runner's output, and every case must pass. A compile error, missing output, skipped case, unsupported command or expired execution does not yield a candidate for adoption. The broker reports counts and at most four public failing case names. Compound Python and Node projects run both supported test suites.

In either language, an operator can explicitly include a **new** regression file alongside source files in the editable paths. Original test files remain outside the editable scope. An added Python file must define ordinary `unittest.TestCase` methods comparing calls on reviewed functions against literal expectations. An added Node test follows the same assertion grammar as a sealed Node test. After adoption a new test becomes part of the frozen baseline on later runs. Python source can also include plain data-holder classes with constructor-initialized fields and ordinary methods that read them.

To check the driver on a controlled local fixture, run `node tests/repository_node_fixture.cjs /absolute/path/to/typescript/lib/typescript.js`. The fixture runs a failing TypeScript change, a passing cross-module repair, and rejects six invalid cases. Use the actual broker in an enforcing Linux OCI environment for an isolation qualification. [Repository adoption and rollback](REPOSITORY_ENGINEERING.md)

### Enroll a function inside an existing Python framework module

For a module with ordinary imports, classes or framework initialization, a broker operator can enroll one existing top-level function. In the pinned bare mirror's operator-owned `ALIAS.check.json`, add a `behavior` object with `path`, `symbol`, `cases` and optionally `new_tests`. Each of the 2–12 distinct cases holds JSON `args` and an `expected` result. Keep this file outside the worktree and restrict access to the trusted evaluator and broker operator. The registration also binds the exact Git commit, execution image, complete-tree command and expected original case count. The conversation receives only the enrolled path, function name and permitted new test names. Enrolling the module permits its bounded source text to enter the model context.

Use the existing attach and materialize approvals for the pinned commit and include the enrolled module in the selection. Start a repository conversation, optionally naming an enrolled new regression file in the editable paths. The broker validates that signatures, imports and every byte outside the enrolled function's body remain intact. The replacement body may use local data transformations, bounded calls to pure built-ins and fixed UTF-8 conversion. A separate module import, model-selected command or replacement of a project test is ineligible. Changes to an already enrolled, approved revision can be continued through subsequent conversations. For a standard unittest discovery profile, new operator-listed test files may add literal input/output assertions. Their cases are counted in addition to the registered original inventory.

The full-tree command and a separate behavior probe operate on the same Git tree in fresh resource-enforced OCI jobs. The second job verifies that each Python package resolves within the checked tree, then matches the exported function’s defining module, source path and compiled body to the registered declaration before calling it. Rebound exports and wrappers with a different implementation require a separate profile. The job returns outputs on the supplied JSON inputs. The broker compares exact JSON values and types to the evaluator's expected vector outside the sandbox; only a boolean and case count enter the public receipt. Original tests, all supplemental tests and the protected check must pass before a candidate is offered for adoption. A changed profile invalidates adoption or publication of an earlier proof. Requiring an additional method, arbitrary framework effects, a different function signature or an unsupported language requires a separate profile.

The same `behavior` registration supports a named exported function in an ordinary JavaScript or TypeScript ES module. Set the full-tree `command` to `node-test`. Before any changed module can execute, a separate data-only OCI job parses the original and proposed versions with the image's TypeScript compiler. It verifies that every character outside the enrolled body is unchanged and validates the proposed statements against the local expression policy. Original classes and imports elsewhere in the module stay in place. Each registered additional Node test must be a newly created conventional test file with scoped assertions. The full-tree job type-checks the TypeScript project, stages ES2020 output, runs standard Node test discovery and reconciles completed, failed, skipped, cancelled and pending test counts. The independent job imports the named export from a fresh build to produce JSON outputs for the evaluator. This profile supports the documented ESM configuration and the `node --test` package script. Projects using other build tools or third-party runtime dependencies must qualify their toolchain separately.
