# Status

Phase 0 complete. This checkout began empty on an unborn main branch with no remote. Development branch codex/private-ai-foundation. Apple Silicon, Python 3.12, Chrome, Ollama model files and Docker Compose are available. The Docker daemon was stopped at initial inspection. No server hardware is present.

Phase 1 verified with a fresh Python 3.12 venv, pip check, idempotent dependency installation and mode 0600 local credentials. Docker Desktop 29.5.3 is available for a deployment drill.

Phase 2. 12 offline gateway tests passed. A loopback Qwen call returned the expected word (31 tokens).

Phase 3. 10 engine tests passed against the integrated storage and registry. Manager, two workers and a second-level delegate finished a mock run.

Phase 4. Durability, recovery, snapshot restore, indexing and visibility verified on file-backed SQLite.

Phase 5. File traversal, unsafe links and raced or replayed approvals covered. The integrated core suite passed all 36 tests.

Phase 6. Chrome exercised Hebrew/RTL sign-in, knowledge creation, task submission, the live execution tree, recipes and English/mobile navigation. Admin, operator and viewer API paths are covered by offline tests. Full task exports and keyset-paged history are project bound.

Phase 7. All nine registered roles use the bounded engine. The native model and an explicit role-to-model mapping were exercised (live and transport-level respectively). Paid provider dispatch was tested only with synthetic transport.

Phase 8. Verified offline archive/restore and rejection of tampering, unsafe files, live writers and occupied destinations. Role keys stay out of Git and repeat setup preserves existing keys. Process metrics, scoped approvals and redacted action audits are available.

Phase 9. 68 tests pass on native macOS and in the Linux ARM64 app container. Chrome RTL/English and mobile smoke passed. Real Qwen direct accuracy was 8/8 exact; full manager summaries scored 5/8 in the final run, with 8/8 operational completions. The first internal-only Docker network failed to publish the host port; the corrected configuration passed the loopback and restart checks.
