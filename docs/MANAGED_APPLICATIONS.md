# Managed application development

## Phase 11 acceptance criteria

The Cloud checkout matched GitHub main at `830f02d5c686e359f11c03e255501ab981e5741a`. All 407 existing offline checks passed before development.

| Capability | Observable gate |
|---|---|
| Author and modify an application | Submit natural language through the conversation API. Record actual model provenance and revisions. Require a passing candidate and explicit adoption. A follow-up starts with the approved descriptor, keeps the original tests and records, and introduces the requested observable feature. |
| Database and REST API | Create, read, update, search, filter and delete synthetic records. Check dashboard counts, typed validation, exact IDs and persistence after both restart and additive migration. Reject stale or destructive changes. |
| Authentication and access | Reject requests without a login, cross-project credentials and unauthorized writes. Distinguish reader and editor permissions. Keep previews on loopback and credentials, sessions and application records out of source archives, model context and logs. |
| Frontend and delivery | Exercise Hebrew RTL forms in Chromium at desktop and mobile widths. Verify real UI changes through independent API reads. Capture a screenshot and check an independently installed archive of the same revision. |
| Lifecycle | Start, stop, restart, inspect health and sanitized logs, enforce expiration and resource limits, and preserve a different project's service and data. |
| Autonomous CRM | Independently submit the creation request and follow-up through Relay. Grade the delivered app against the challenge. Record every bounded real-model attempt, provider identity, failure and intervention. The independent evaluator stays outside generated projects, build bundles and model inputs. |

Codex authors the platform and evaluates it. Deterministic model/provider tests use unrelated public fixtures. A working fixture app exercises the real service without demonstrating that a model designed the CRM.

## Start a managed application

Use the selected Codex Cloud Linux environment for development, previews and validation. Run the native broker and Relay under the same unprivileged account. The preview browser must be able to reach the broker's loopback listener. Managed workers require Linux pidfds and Python's standard SQLite library with STRICT tables. The worker runs the reviewed schema interpreter, HTTP server and renderer directly.

To run only managed applications, open a Cloud terminal in the Relay checkout with its Python environment already installed. Choose an owner-only broker directory. This profile accepts the broker probe and managed-application operations and runs independently of Docker and Podman.

```sh
umask 077
relay_dir="$HOME/.relay-managed-apps"
install -d -m 700 "$relay_dir"
.venv/bin/python -m execution.broker --managed-apps-only \
  --socket "$relay_dir/relay.sock" --root "$relay_dir/state"
```

In Relay's Cloud terminal, run `export RELAY_EXECUTION_SOCKET="$HOME/.relay-managed-apps/relay.sock"` and start Relay with the usual owner configuration. Model-driven design uses a locally configured inference provider. The full engineering broker also supports these operations and retains the separate OCI requirements for executing project code. [Full engineering broker setup](ENGINEERING.md)

1. In **Conversations**, select a project and **Managed application**. Describe the records, required fields, search, filters, dashboard and language. Use synthetic examples. API clients can post `{"mode":"application","prompt":"…"}` to `/api/projects/{project}/conversations/{conversation}/messages` and follow the returned run ID.
2. In the project's **Managed application** panel, choose **Inspect application** and **Review application candidate**. Read the descriptor, declared test results and base/candidate revisions. The initial base revision is null. A follow-up uses the currently adopted descriptor. A stopped service retains its database.
3. As a Relay administrator, stop a running instance before adopting a changed schema. Choose **Adopt candidate** and confirm the operation. The broker compares the reviewed base with the installed revision and applies the migration in one transaction. A stale base requires a new review against the current installation.
4. Choose **Start application** and confirm. Use **Show application access** to reveal the private address and role passwords. Open the address in a browser on the broker's host and sign in as a reader or editor. Hide the access details after use. A managed instance expires after 15 minutes by default. **Restart application** creates a fresh address, role passwords and sessions over the same records.
5. **View lifecycle log** shows timestamps, event types and revisions. **Export application** returns a private ZIP download for the installed revision. The download expires after 15 minutes, independently of the running instance. Retain the receipt's SHA-256 to check the downloaded bytes.

### Supported designs and changes

A descriptor describes one collection with 1–16 typed fields, English or Hebrew labels, literal search over selected fields, exact filters and a dashboard grouped by a choice field. Field types are text, email, integer and a list of choices. Records have server-assigned integer IDs. The renderer supplies the forms, paginated list, dashboard and layout direction. Each descriptor declares 2–24 named record-acceptance cases, including both valid and invalid input. The broker runs them against disposable SQLite data. Project examples and labels enter model context and the ZIP, so use synthetic values there.

A candidate for an installed app must preserve its resource key, existing field keys, types, requiredness, defaults, allowed options, search and filter keys, dashboard grouping and original named cases. Labels and field order can change. Adding an optional field or an additional choice preserves old rows. A new required field needs a valid default when existing rows lack a value. Proposal rehearses migration against a private SQLite snapshot, and adoption rechecks the live database. Failed changes roll back inside SQLite. Reviewable candidates expire after one hour and each project retains up to eight. Submit the goal again against the current revision if the candidate expires.

## Relay management API

Use a Relay operator or administrator bearer credential for `POST /api/projects/{project}/engineering/actions`. The JSON envelope contains `operation` and `arguments`. For an administrator operation, first post that envelope to `/api/projects/{project}/engineering/approval`. Review the returned operation and state, then post the identical envelope with its `approval` token to the actions endpoint. Each challenge can be claimed once within five minutes. A lifecycle challenge also binds the reviewed instance and installed revision.

| Operation | Arguments | Access and result |
|---|---|---|
| `application.inspect` | `{}` | Operator. Installed descriptor, revision, status and candidate revision pairs. |
| `application.review` | `base_revision`, `candidate_revision` | Operator. Exact candidate descriptor and declared test results. |
| `application.adopt` | `base_revision`, `candidate_revision` | Administrator approval. Installs the reviewed candidate while the service is stopped. |
| `application.start`, `application.restart` | `revision` | Administrator approval. Returns instance ID, revision and private preview URL. Starting an already running instance returns its current address. |
| `application.stop`, `application.access` | `{}` | Administrator approval. Stop preserves records. Access reveals the current preview URL and the two role passwords. |
| `application.status`, `application.logs` | `{}` | Operator. Reports service health, or bounded lifecycle events. |
| `application.export` | `revision` | Operator. Returns the descriptor revision, release ID and a private delivery receipt with a ZIP checksum. |

## Application REST API

The worker has its own origin on a dynamically allocated loopback port. Prefix every route below with the private preview path, including its trailing slash. Use the exact HTTP origin from the private URL for the `Origin` header on all POST, PATCH and DELETE requests. A successful login sets a scoped `HttpOnly; SameSite=Strict` cookie. Preserve the cookie and return the JSON response's `csrf` value in `X-CSRF-Token` on later mutations, including logout.

| Method and relative route | Payload or result |
|---|---|
| `GET health` | A ready service returns `{"status":"ready"}`. |
| `POST api/login` | Send `role` (`reader` or `editor`) and `password`. Returns `role` and `csrf`. |
| `GET api/session`, `POST api/logout` | Read the current session or end it. A signed-out session returns `{"role":null}`. |
| `GET api/spec`, `GET api/dashboard` | Both roles can read presentation fields, total count and grouped counts. The descriptor's test cases stay private to the Relay control plane and source delivery. |
| `GET api/records` | Returns `{"items":[…],"total":N}` in descending ID order. Optional parameters are `search`, `filter.<declared_field>`, `limit` (1–100, default 50) and `offset` (0–2000). |
| `POST api/records` | Editor sends a flat JSON object of field values. Returns the created row and HTTP 201. |
| `GET api/records/{id}`, `PATCH api/records/{id}`, `DELETE api/records/{id}` | Read one row, change selected fields or delete a row. Editors can change and delete. Each successful operation returns the corresponding row. |

API requests have a 32 KiB JSON body ceiling. The store bounds each record to 8 KiB and each project to 2,000 records. Wrong credentials or a missing session return 401. Wrong origin, invalid CSRF or a reader mutation return 403. An unknown record or capability returns 404. Error bodies contain short codes. [Authentication and process boundary](../SECURITY.md#managed-application-boundary)

## Run an exported application offline

Compare the ZIP's SHA-256 with its private download receipt. Extract it into a fresh directory in Codex Cloud. The release includes `app.json`, the trusted schema, worker and renderer source, `run.py`, a test entry point, a release manifest and a README. The release ID covers the descriptor revision and the seven source, guide and test file digests in the manifest. The ZIP includes the descriptor's test examples. Actual database rows, role passwords and session state stay in the broker's state directory.

From the extracted directory on unprivileged Linux with Python 3.12, use a fresh state directory outside the extraction.

```sh
python3.12 -I -S -B run.py verify
python3.12 -I -S -B test_application.py
python3.12 -I -S -B run.py install --state ../app-state
python3.12 -I -S -B run.py serve --state ../app-state --ttl-seconds 900
```

While the worker runs, open the address saved in the owner-only `../app-state/open-url.txt` from the same host. Read the role password from `editor.pass` or `reader.pass` in that state directory. The standalone install keeps its passwords between restarts. Each start creates a new address and invalidates earlier sessions. Stop the foreground server with Ctrl-C. Keep the state, credential files and any backups private.

To upgrade, keep the old release, verify the new extraction and stop the worker. From the new release use the prior descriptor revision and a fresh backup path.

```sh
python3.12 -I -S -B run.py migrate --state ../app-state --from-revision OLD_SCHEMA_SHA256 --backup ../app-backup
python3.12 -I -S -B run.py serve --state ../app-state
```

To recover the pre-upgrade state, stop the new worker and run the previous release's `serve --state ../app-backup`. The backup contains the earlier database and passwords. Changes made since that backup remain in the newer state directory.
