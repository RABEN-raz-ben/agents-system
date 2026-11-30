# Task ledger

- [x] Phase 0 · Inventory and architecture decisions.
- [x] Phase 1 · Runtime and setup.
- [x] Phase 2 · Gateway.
- [x] Phase 3 · Delegation.
- [x] Phase 4 · Durable tasks and knowledge.
- [x] Phase 5 · Tool controls.
- [x] Phase 6 · Operator console.
- [x] Phase 7 · Role catalog and model integration.
- [x] Phase 8 · Security, metrics and backups.
- [x] Phase 9 · Acceptance and regression tests.
- [x] Phase 10 · Server handover.

## Open field and expansion work

- [ ] On the selected server, validate NVIDIA drivers, CUDA/VRAM, both local inference profiles and sustained 1/2-task throughput with the owner's real workload.
- [ ] Evaluate Hebrew and English model candidates with a human-scored reference set, particularly manager synthesis and factual accuracy.
- [ ] Verify tailnet access policy from an allowed and a denied device if remote access is enabled.
- [ ] Add pretrained embeddings or a vector index if the project corpus outgrows scoped term/co-occurrence retrieval.
- [ ] Evaluate process-isolated execution, MCP integrations, Git and service administration as individually authorized capabilities. Host configuration currently owns agent/model definitions.
- [ ] Push this development branch and open a PR once the intended Git remote is supplied.
