# Relay branch consolidation
Main base: `6b62c3e868dc16c7f1127b8e2dfa3399a1cdffa5`. Retain history and use main for development and installation. This change does not delete or rewrite refs.

| Existing branch | Disposition |
| --- | --- |
| `codex/adaptive-learning` | PR #12 already squash-merged. The branch and its squash commit have identical repository trees. |
| `codex/personal-learning-controls` | PR #13 already squash-merged. The branch and its squash commit have identical repository trees. |
| `razo/lab-unique-pair-ids` | PR #11 already squash-merged. The branch and its squash commit have identical repository trees. |
| `razo/verify-audit-archive` | PR #10 already squash-merged. The branch and its squash commit have identical repository trees. |
| `codex/local-learning-setup` | Keep the useful standalone launcher from `5ef16fbb90dcb157a5e3660e0d1096450c6c6a4d`, adapted to the current Coordinator, Worker, and default quotas. Do not replace the current adaptive learning, dashboard, schema, or Runtime policy with the older experiment's implementation. |

Standalone setup creates separate local state and a learning-only Worker. It does not install a background service, load a model, raise quotas, or enable research automatically. It does not migrate the old experiment directory. A real model run on supported hardware is a separate check.
