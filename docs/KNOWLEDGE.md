# Project memory

Select a saved project, then open **Knowledge → Project memory**. The original **Project library** remains available for shared and agent-specific notes and the private reports saved by Research. The memory dashboard gives records a category, source, revision and status.

[Hebrew dashboard with test records](project-memory-he.png)

## Record and review what Relay knows

Record requirements, architectural decisions, constraints, known issues, completed work, workflows, solutions and lessons. Use a short, stable topic key such as `database` to identify entries about the same decision. Relay flags active records with the same category and topic key when their text differs. Open each record to review the source and revision history. Update a user-authored record, or mark an outdated entry **Stale**. Approval is required again to revise a standing preference.

| Trust shown in Relay | Origin |
|---|---|
| Recorded by user | A manually entered project record |
| Approved by user | A standing preference explicitly approved by an administrator |
| Observed | An engineering run with recorded verification evidence |
| Model assumption | A manually labeled assumption awaiting corroboration |
| Untrusted source | Text extracted from an imported document or managed repository |

Use **Allow use in model context** to make a record eligible for retrieval during conversation and engineering runs. The checkbox starts clear for new manual records and imports. Retrieval excludes stale and conflicting records from model context. A retrieved preference guides text generation within the existing conversation policy. Tool permissions and approvals remain controlled by the application.

Relay records reusable workflows and successful solutions from verified engineering deliveries. Exhausted verification attempts can produce a lesson with the originating run ID. Review these observed records and enable model context individually when you want Relay to reuse them.

Search in Hebrew or English and filter by category, trust level and status. **Rerank search results** adds phrase and coverage signals to the retrieval score. Open a result to see its exact provenance and previous revisions. For a completed conversation run, **Project memory sources** shows which records were retrieved, their scores, and which references appeared in the answer. Review the source against the answer for consequential decisions.

**Export memory JSON** downloads all current project records. Select **Include revision history in export** to include prior versions. An administrator can delete a record after confirming it. Deleting it removes its stored versions and index entries from live memory. Existing exports, backups and prior conversation replies follow their own retention. [Backup and recovery](../BACKUP_AND_RECOVERY.md)

## Continue earlier work

Open the previous chat from **Conversations** to continue a project. Relay keeps the transcript and carries a limited set of excerpts from older turns alongside recent messages. A new chat in the same project can retrieve relevant records that are allowed in model context. When the previous run is resumable, **Resume run** reuses its completed checkpoints. Review the execution plan and cited memories before proceeding.

## Ingest a document or index source

Use **Import and index** to select a UTF-8 text, Markdown, CSV, PDF, DOCX or supported project file. Uploads are limited to 192 KiB and extraction to 48 KiB. Relay records the source digest and truncation status, and treats extracted text as untrusted. PDF support reads the text layer with Poppler. DOCX support reads the main body. PDF and DOCX require the network-disabled execution broker. [Broker setup](ENGINEERING.md)

**Refresh repository index** indexes up to the first 12 KiB of each supported text file from the selected project's managed base worktree. Relay compares content digests to reuse unchanged entries and marks missing files stale. After the first index, edits through the managed source API trigger a refresh. Use the dashboard to refresh again when a revision is stale or after changes made outside that API. Deleting an indexed record excludes its path from future refreshes and leaves the original file in place.

## Enable semantic search

With no embedding settings, Relay uses local lexical search. An administrator can opt into semantic embeddings with an already installed multilingual Ollama model. Use a private host-local Ollama endpoint and retain its local-only settings. Add these settings to the Relay service and restart it.

```dotenv
MEMORY_EMBED_URL=http://127.0.0.1:11434/api/embed
MEMORY_EMBED_MODEL=YOUR_INSTALLED_LOCAL_EMBEDDING_MODEL
MEMORY_EMBED_TIMEOUT_SECONDS=4
```

Use a literal loopback address as seen by the Relay process. The app keeps a bounded embedding cache in SQLite keyed to the installed model digest. If the provider is unavailable or exceeds the deadline, retrieval uses lexical results and labels the fallback. An administrator provisions embedding models. Review the retrieval benchmark before choosing a model for your corpus. [Testing](../TESTING.md) · [Ollama embedding API](https://docs.ollama.com/api/embed)

## Use the API

The examples use an existing project called `inventory` on the private loopback server. Put the operator key in `OPERATOR_TOKEN` first. Preference creation, preference edits and deletion require an administrator key.

```sh
memory_url=http://127.0.0.1:8780/api/projects/inventory/memory
curl --fail-with-body -H "Authorization: Bearer ${OPERATOR_TOKEN}" \
  --json '{"category":"decision","title":"Inventory storage","content":"SQLite is the source of truth.","key":"database","model_context":true}' \
  "$memory_url"
curl --fail-with-body -H "Authorization: Bearer ${OPERATOR_TOKEN}" --get \
  --data-urlencode 'q=inventory storage' --data-urlencode 'category=decision' \
  --data-urlencode 'status=active' --data-urlencode 'rerank=true' "$memory_url"
```

Fetch `/{id}` to inspect provenance and revisions. Include the current `expected_revision` when updating or deleting. `GET /export` uses `next_offset` to page through a project and accepts `include_revisions=true`. `POST /ingest` accepts `filename`, `content_base64` and `model_context`. `POST /repository/refresh` accepts `model_context` and returns the scanned revision and change counts.

The Chrome acceptance runner saves a Hebrew dashboard screenshot when given `--memory-screenshot output/playwright/phase4-memory.png`. It exercises the real local API and SQLite. The conversation in that test uses Mock generation. [Verification commands](../TESTING.md)
