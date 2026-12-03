# Project integrations and research

Open **Integrations** in the Relay console and choose a project. Sign in with the administrator key to install a built-in provider. Installation leaves it disabled. Review the configuration, set a credential separately if required, and enable it. An operator can request an individual capability. The approval card shows its effect, exact arguments, destination scope and expiry. The administrator approves or denies that request. Review receipts on the same page. The Research page uses the same approval process and shows the saved document in the project library.

Each approval is single use and expires after five minutes. Restarting Relay, disabling an integration, editing its configuration, rotating its credential or removing it invalidates pending requests. Editing configuration also removes its credential and disables the integration. An approved action already in flight can finish. Treat an interrupted or timed-out write as uncertain and check the remote state before approving another attempt.

| Effect | Example |
|---|---|
| Read | Retrieve a public document, inspect a repository or run a scoped health check |
| Reversible write | Create an explicitly reviewed GitHub branch |
| External communication | Send a public search query, post an issue comment or open a draft pull request |
| Destructive | Call a preconfigured HTTP DELETE operation |
| Production | Trigger a preconfigured deployment endpoint |

Relay has a personal workspace shared by the operator and administrator. Project scope binds configuration, approval and results to the project. Use separate Relay installations for separate owners.

## Web and cited research

In an ordinary conversation, **Automatic** mode checks the latest message for English or Hebrew requests for public sources, changing facts and explicit source URLs. For example, ask “מה הגרסה האחרונה של פייתון?” or “Summarize https://docs.python.org/3/”. Under **Integrations → Search automatically when needed**, administrators can grant or revoke standing permission per project. Without the grant, the built-in profile stages each search for approval. With it, qualifying public questions start an approved source check. Greetings, conversation, explanations of stable topics and creative requests stay in the local chat. If the topic is missing, the local answer can use the conversation or ask for clarification. A bounded classifier can help with specific public service questions that already have an operational cue. The outbound search uses up to 360 characters. A longer public question, up to 1,200 characters, requires review of the shortened search while the full wording remains available to the verifier. A follow-up can reuse the immediately preceding completed public search within 360 characters total. A request with up to four named HTTPS URLs, each at most 512 characters, requires approval for the exact URLs. Adaptive research chooses an initial number of sources from the question, using the local research model when available. An individual approval or the adaptive standing permission can authorize one additional keyword query and further reads within the server page budget (default eight). An existing project can opt in through Integrations. Its earlier standing permission retains its scope. A single publisher, copied passages, or an unrelated second page do not establish independent support. With secondary discovery enabled, Relay can send the displayed public subject to Mwmbl and look up Wikipedia references for publisher leads. Each cited publisher is fetched separately. With link following, secondary discovery and a recovery allowance approved, failed publisher reads can be replaced by up to four additional attempts on references from the article. The receipt records the allowance and each attempt. A corroborated finding includes two numbered citations and the report retains an exact passage from each publisher. Searches through project-configured Web profiles also show the exact request for approval. During an approved check, the chat status shows the hostname at search or page retrieval, then signals when Relay is preparing the reply. Numbered citations link directly to their sources. The **Sources** disclosure under the reply shows each cited page’s title, host and excerpt, including when you reopen the chat. The full report is saved to the project library.

Phrasing such as “בלי לבדוק באינטרנט” keeps the turn local. A mixed turn can stage just an intact, independently meaningful public question for one administrator review. The answer identifies that narrower scope. Personal narratives without a separable public question and common signs of private content stay local. Multi-sentence and model-classified questions need individual review. These reviews cannot silently seed a later automatic follow-up. Review the displayed arguments before approving any transfer. If a configured project has disabled Web access or restricted the eligible sources, chat respects that setting. A declined or expired approval ends that check. Submit a new message to request a fresh review.

The built-in profile uses `{"search_provider":"duckduckgo","discover_sources":true,"allowed_hosts":[]}`. The research receipt records the query and its destination scope. Each source is read without credentials. For supported weather in a named city, Relay starts with Open-Meteo when the receipt authorizes it. The geocoding request sends the city name and language. The forecast request sends coordinates and returns timestamped local conditions. A supported Hebrew rain question uses the model estimate for completed local hours. For a supported men’s club last-match score, the built-in profile starts with the approved ESPN schedule to identify the opponent, date and goals for and against. General search can continue within the approved scope when a dedicated source is unavailable. For a supported coding-tool comparison or alternatives request, Relay first reads up to the requested limit of official project READMEs. If none can be read, it searches DuckDuckGo. Suitable public topics can use one Hebrew or English Wikipedia search with conversational prefixes removed when DuckDuckGo is unavailable, returns no links, or yields no readable pages. The receipt lists the secondary search endpoint and article limit. Relay requests bounded plain-text article extracts through that endpoint and links to the corresponding articles. If both routes are exhausted you can supply a public source URL in chat or configure Brave with `discover_sources: true` and a subscription token to discover sites using that provider.

For a project-specific policy, install a `web` integration. This example allows source retrieval from two public domains and uses credential-free English Wikimedia search.

```json
{
  "search_provider": "wikimedia",
  "language": "en",
  "allowed_hosts": ["en.wikipedia.org", "docs.python.org"]
}
```

Wikimedia searches the English or Hebrew Wikipedia selected in settings. Include its exact language hostname in `allowed_hosts` to use its results. For Brave, use `"search_provider": "brave"`, choose source hostnames, and store a Brave Search subscription token in **Credential**. With a fixed host list, only allowed hosts appear in results. Brave requires an account, and its plan determines billing. For these project-configured profiles, the search text leaves Relay when an administrator approves the request. Use public questions, and supply explicit HTTPS sources to skip search. [Wikimedia Search API](https://www.mediawiki.org/wiki/API:Search) · [Brave Search API setup](https://api-dashboard.search.brave.com/app/documentation/web-search/get-started)

Ask “Find sources on continental drift” or “תמצא לי מקורות על תנועת היבשות” to research a general question in chat. A fresh search approval lists up to four additional linked public page reads across two link levels. Administrators with an existing automatic search grant can enable **Follow links from search results** in Integrations. A request listing specific source URLs reads only those URLs.

Relay ranks visible links by their labels, paths and overlap with the question. When choosing a passage from a long page, rare question terms receive more weight than words repeated throughout the document. A Wikipedia fallback can return up to eight external references alongside an article introduction. If the introduction is insufficient, Relay can spend one of the four attempts on a longer extract from the best matching article, verifying its page ID and exact title. Links from the resulting pages share the remaining attempts. Failed reads count toward the bound. The private report records the parent URL and depth of each linked source it cites. [MediaWiki external references](https://www.mediawiki.org/wiki/API:Extlinks)

The number of ranked sources depends on the approved research plan and server limits. When link following is approved, sufficient evidence can stop the search early. On every research route a local model proposal goes through a separate local support check against the source passages. Synthesis and verification share a configurable token and call allowance within a model deadline of at most 40 seconds. The deterministic ledger can retain individual supported findings when other conditions are open. The same model can make mistakes in both calls. For news and weather, Relay checks the requested topic, entity and date against fetched evidence. Wikipedia can help with suitable background research. Current news and weather require relevant dated evidence. Chat cites supported findings, identifies missing verification for partial findings and gives a short explanation when it finds no usable evidence. Each source includes a stable report-local citation, exact URL, timestamp, document digest and excerpt digest. When a local model is configured for research, Relay accepts interpretations with valid source IDs and exact quotes from their excerpts. Quote matching checks the reference, while interpretation and source independence still warrant human review. With Mock, unavailable inference or rejected claims, the report uses actual ranked excerpts. The completed receipt and private project document are written together. CSV/TSV and HTML tables preserve row context. PDF extraction needs the isolated document broker. Configurable ceilings and remaining validation gates are in the [research checkpoint](RESEARCH_CHECKPOINT.md).

### Isolated browser

With the host broker configured, the `browser.snapshot` capability is available. Supply one main URL, up to two additional URLs and bounded actions such as `fill`, `click`, `expect_text` and local `navigate`. Relay fetches approved public HTML through the HTTPS gate, sanitizes it to a static snapshot, stages it in the existing networkless Chromium runtime and returns assertions and a screenshot. Use linked approved pages or their staging paths `/`, `/page-2.html` and `/page-3.html`.

Scripts, original styles, frames, remote subresources and outbound form actions are stripped. Filling a form or clicking its submit control tests the staged UI locally. Dynamic JavaScript sites, login sessions, remote form submissions and original visual fidelity are outside this browser profile. Screenshots use the existing short-lived loopback delivery origin and are intended for the broker host. [Host broker setup](ENGINEERING.md)

## GitHub

Install `github` with `{"repository":"OWNER/REPO","base_branch":"main","write":false}`. Public inspection can run without a token. To inspect a private repository, create a fine-grained token scoped to that specific repository and grant read access to the resources used, including Contents, Issues and Pull requests as needed. Set the token in **Credential**.

The read profile supports repository metadata, bounded source reads, branches, open issues, open pull requests and pull request patches. Set `write` to true only for a profile that needs reviewed mutations. Scope token permissions to each operation. Branch creation requires Contents write and an exact commit SHA. Issue comments require Issues write. Draft pull requests and commit-bound PR review comments require Pull requests write. The review posts a comment against the approved commit. Merging, force pushing, deleting branches and changing repository settings are outside this adapter. [Fine-grained tokens](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens) · [GitHub REST permissions](https://docs.github.com/en/rest/authentication/permissions-required-for-fine-grained-personal-access-tokens)

### Reviewing an exact GitHub draft

In the project's GitHub profile, request `branch.inspect` with `{"name":"relay/example"}` and again with the configured base branch name. Each response gives the exact branch name and full head commit. Use `issue.inspect` with `{"number":7}` for one issue's title, body, state and URL. Relay checks the returned issue number and rejects pull-request records on this route. The project profile determines the repository for every read.

The `pull.create_pinned` operation takes `branch` (the suffix under `relay/`), `title`, `body`, `head_sha` and `base_sha`. A write-enabled GitHub profile and a scoped credential are required. In the administrator review, check the message, commits, two branch GET destinations and final pull-request POST destination. After approval Relay reads both branch tips. A mismatch ends the request before publication. GitHub's creation endpoint takes mutable branch names, so a change can still occur during the POST. Relay checks the returned draft flag, repository identities, refs and commit SHAs and records an uncertain outcome if confirmation differs. Inspect the repository before taking further action.

To have Relay prepare the text, review an open issue, both branches and a `compare.inspect` read of those commits. Comparisons must be ahead of the configured base, with at most 30 commits and ten changed source paths. Open **Prepare a draft pull request** in Integrations and select those four completed reads. Relay builds the title from the issue and the body from the exact commit pair and file change counts. Preparation creates a pending local approval.

The API equivalent is `POST /api/projects/{project}/integrations/prepare-pull-request` with the integration ID and four completed approval IDs in `issue`, `base`, `head` and `comparison`. Reads must belong to the currently enabled project integration revision. The separate administrator decision for `pull.create_pinned` requires both `approve: true` and `acknowledge_branch_race: true`. The checkbox starts clear. It authorizes one branch-based submission that may already have created a draft at different commits if GitHub cannot confirm the reviewed tips. An uncertain outcome requires manual reconciliation. The existing `pull.create` remains available for an expressly reviewed branch-name draft.

### Deliver an adopted checkout change to a fresh branch

An administrator can bind one host-configured checkout source to one GitHub repository in a project profile with `{"repository":"owner/repository","base_branch":"main","write":true,"checkout_source":"invoice"}`. The source alias must identify the same Git history. The normal profile and all existing read and PR operations also work without this setting. Use a repository-scoped credential with Contents write for Git objects and branches, and Pull requests write for the draft. Review the target and the exact changed code before granting either transfer.

1. From **Integrations → Deliver adopted code to GitHub**, enter the pinned Git commit and the three IDs from the broker's adopted, verified change. Choose a fresh branch suffix. An operator can prepare a request. The approval card can display the adopted diff from the local broker. An administrator reviews the source alias, file paths and digests, full Git tree, destination repository and branch. Approval sends the changed UTF-8 contents to GitHub and may create objects there even if GitHub subsequently refuses the branch.
2. Relay fetches the configured base and confirms the new branch is absent. It writes the file changes over the pinned base tree and checks the returned **entire tree ID** against the broker's reconstruction, including unaffected paths and executable modes. It creates one commit with that tree and the pinned parent, checks the base again, then creates `refs/heads/relay/<suffix>` and reads the branch and commit back. Its only reference mutation is creation of a fresh branch. A concurrent base move can leave the feature based on an older commit. Draft preparation and submission retain and recheck the original pins.
3. Select the confirmed branch, enter the draft title and body, and review the separate PR approval. The stored request links the delivery receipt and both Git commit IDs. The administrator acknowledges the branch race before publication. If either action reports an interrupted or uncertain outcome, choose **Check remote state** and approve the read. A matching branch observation can be used to prepare a draft. A matching draft observation records the PR number, URL and both commit IDs. A moved or missing branch, closed or changed draft, or nonunique result leaves the publication unconfirmed. The read preserves the original receipt and sends no external mutation.

API clients use the project integration routes below. Every preparation returns an approval with an ID. Decide each at `POST /approvals/{id}/decision` with the administrator role. All three routes are relative to `/api/projects/{project}/integrations`.

| Route | Request fields |
|---|---|
| `POST /prepare-delivery` | `integration`, `commit` (40 hex), `candidate_id` (32 hex), `base_revision` and `candidate_revision` (64 hex), and `branch` (fresh suffix). The private broker supplies source bytes and computes the full candidate tree. |
| `POST /prepare-delivery-draft` | `integration`, `receipt` of the completed branch publication or reconciliation, `title` and `body`. The decision also needs `acknowledge_branch_race: true`. |
| `POST /reconcile-delivery` | `integration` and `receipt` of a completed, uncertain or interrupted publish or pinned draft from the current integration revision. The subsequent approval grants only GET requests. |

Delivery accepts up to ten added or modified regular files and 24,000 UTF-8 bytes total. GitHub Actions configuration, credentials, deletions and symlinks are outside the profile. Each adapter operation has an 18-second deadline and a 128 KiB response bound per request. Relay keeps file content in the broker and sends it directly to the approved API host during publication. The approval stores SHA-256 digests for review. A second broker export at dispatch must reproduce the reviewed manifest. The host controls the source-to-repository mapping, the broker controls the adoption proof, and the administrator controls the one-use external action. Rerun the authenticated API fixtures with `.venv/bin/python -m unittest tests.test_integrations`. A live designation requires a separately authorized test repository, scoped credential, fresh branch and an explicit source transfer.

### Attended live delivery and cleanup rehearsal

`scripts.accept_github_delivery` qualifies a disposable branch on **RABEN-raz-ben/agents-system**, targeting **main**. It requires an already-adopted change in an operator-prepared, disposable broker project. Supply the explicit commit, candidate ID, verified base revision and verified candidate revision from that project. The operator provisions a dedicated credential in `RELAY_ACCEPT_GITHUB_TOKEN` with access to this repository, Contents write, Pull requests write and an identifiable account. The runner checks `GET /user`, repository identity and the exact main tip. It leaves host Git credentials, the current checkout and production permissions alone.

```sh
python -m scripts.accept_github_delivery preflight
python -m scripts.accept_github_delivery prepare --state "$job_dir" --broker-socket "$broker_socket" \
  --project "$project" --source "$source" --commit "$base_commit" --candidate-id "$candidate_id" \
  --base-revision "$base_revision" --candidate-revision "$candidate_revision"
python -m scripts.accept_github_delivery publish --state "$job_dir" --confirm "$published_plan_digest"
python -m scripts.accept_github_delivery draft --state "$job_dir" --confirm "$draft_plan_digest"
python -m scripts.accept_github_delivery cleanup --state "$job_dir" --confirm "$cleanup_plan_digest"
```

Choose a fresh absolute path under a private temporary directory for `job_dir`. Default preflight checks prerequisites locally. Supply the same socket and pin options with `preflight --check-remote` for read-only identity, base and adoption checks. **Prepare** reads the trusted broker export, checks the proposed branch is absent, records a new `relay/accept-<random>` suffix and displays the specific publish digest. The plan rejects changes under `ops/run_inspector/`. Each subsequent command accepts only the digest printed for its action. The applicant's local Relay state and approval ledger survive process restarts. The live token stays in memory and must be supplied again for each stage. A fresh `--output` filename saves the returned JSON.

After response loss on publish or draft, run `python -m scripts.accept_github_delivery reconcile --state "$job_dir"`. It reads and verifies the prior effect through Relay. It does not submit another mutation. Use `status` to inspect the current stage and next confirmation. After creating only a branch, the printed branch-only cleanup digest applies if no draft was submitted and a read shows that no open PR uses the branch.

Cleanup verifies the exact account, repository ID, test branch, tested head tree, parent, marker and PR ownership. Closing targets only the recorded PR number after verifying the approved title, body, refs, SHAs, draft and unmerged state. It reads closure back. Only the disposable test ref can be deleted. The cleanup helper runs system Git in an empty private repository with hooks, redirects and inherited credentials disabled. It passes the dedicated credential only to the fixed HTTPS repository URL and sends a single deletion protected by `--force-with-lease=<exact-ref>:<expected-SHA>`. A moved branch prevents deletion. The runner records each cleanup claim before dispatch and verifies that the closed PR and absent test ref can be observed. After interruption, rerun cleanup with the recorded digest to observe completed effects. An unresolved prior mutation requires operator inspection. Main, other refs, repository settings and permissions are outside its mutation scope.

The repeatable offline test exercises these same commands through real Relay API entry points and durable SQLite, with a fixture broker and GitHub transport. Real service acceptance additionally requires the live, scoped credential and the independently verified checkout. Run `.venv/bin/python -m unittest tests.test_integrations.IntegrationAPITests.test_attended_delivery_qualifier_resume_and_safe_cleanup`.

### Request and retry behavior

API clients can supply an optional `idempotency_key` on `POST /api/projects/{project}/integrations/actions` alongside `integration`, `capability` and `arguments`. Use 1–96 ASCII letters, digits, underscores or hyphens. Persist a key per intended action before the first request. Relay stores a digest and binds it to the exact project, integration revision, destinations and arguments in the same SQLite transaction as the approval. A matching retry returns the original approval or receipt. A changed binding returns HTTP 409. A decision may be claimed once. Retrying a resolved decision returns HTTP 409.

For writes, equivalent unkeyed requests reuse pending, executing, completed and unresolved receipts. After a **confirmed completion**, a new explicit key can stage a deliberately repeated action for a **fresh administrator approval**. A fresh key for an equivalent uncertain or interrupted write returns the existing receipt. For draft PRs an unresolved request for the same repository and source branch also blocks changes to the title, pins or draft operation as a way of resending it. Known preflight failures marked `dispatch: not_sent` can be reviewed again against current state. Restarts invalidate outstanding approvals and preserve interrupted claims for review.

If the connection drops after a mutation, its receipt can report `status: uncertain` and `error.dispatch: unknown`. Inspect the upstream service and retain its evidence with the original receipt. Relay does not automatically retry an external write with an unconfirmed outcome. Ordinary reads without keys continue to fetch current data. Simulated transport results establish request scoping, receipt behavior and retry handling. Operational verification of live provider permissions, availability and effects requires an authorized account and separate evidence.

## Fixed HTTP and infrastructure

Install `http` to expose a finite set of operations on one public HTTPS origin. Each operation declares its path, HTTP method, effect, response format and optional typed inputs or fixed query. Declared inputs become query parameters for GET or HEAD, and a JSON body for writes. Put credentials in the credential field and set `auth` to `bearer` if required. Avoid placing credentials or signed URLs in configuration or arguments.

```json
{
  "origin": "https://api.example.com",
  "auth": "bearer",
  "operations": {
    "service_status": {
      "method": "GET",
      "path": "/v1/status",
      "effect": "read",
      "format": "json",
      "inputs": {"region": "string"}
    }
  }
}
```

The `infrastructure` kind constrains operations to the names `health`, `logs`, `metrics` and `deploy`. The first three are GET reads. Deploy is a bearer-protected POST with the production effect. Configure only exact reviewed paths on an operator-controlled public facade. Have the service pin the deployment target and verify idempotency on its side. Return relevant, sanitized log or metric data and exclude credentials and private payloads. Relay denies private and loopback service endpoints.

## MCP

The administrator supplies one public HTTPS server and protocol revision. Discovery itself needs approval. Add each reviewed tool to the server profile with a pinned schema digest and explicit side effect. Tool changes require review and reconfiguration. [MCP setup and protocol support](MCP.md)

## Credentials and recovery

Use one upstream least-privilege credential per profile and rotate it through the administrator control. After successful rotation, revoke the previous credential upstream. Relay stores the secret in an OS-protected local directory outside its database and regular snapshot. Use FileVault or LUKS and protect backups with encryption. A transplanted database can contain opaque credential references whose files are missing. An affected capability fails closed until an administrator sets a replacement. Review pending actions after restoring to a new host. [Security boundary](../SECURITY.md) · [State recovery](../BACKUP_AND_RECOVERY.md)
