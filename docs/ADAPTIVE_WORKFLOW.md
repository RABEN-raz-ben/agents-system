# Adaptive execution and strategy experiments

Select **Adaptive workflow** in the existing conversation execution controls. This mode accepts a model proposal for a small dependency graph. Auto considers it when the existing router selects a staged workflow and the operator chose Deep or Strong. Short requests can still use the direct path. Direct, Specialist, Multi-Agent and Fixed Workflow remain available. A rejected adaptive proposal can fall back to a bounded existing mode. The saved plan records which mode ran.

## Runtime

1. Relay keeps the original goal, operator limits and code-derived checks. The planner suggests work objectives, temporary roles, an execution profile, expected evidence and dependencies. A small task can run as one agent.
2. The compiler validates IDs, dependency order, cycles, duplicate objectives, depth, profile availability, tool grants and resource limits. Temporary agents are scoped to one run and use existing model routes. The only model-proposable tool in this graph is project memory search, available for an explicit project-memory request and a registered profile with that grant.
3. The conversation scheduler starts eligible steps in bounded batches. Every completed contribution is saved before dependents can see it. A dependency may select a branch on the recorded success or failure of an earlier step. Each requested contribution has a recorded lifecycle through the saved step, checkpoints and events. A skipped branch is settled without model execution.
4. After a recoverable contribution fails, an explicit failure branch can run. If the plan has no repair for that contribution, a single permitted revision can add a text-only repair and redirect unfinished dependents. Goals, global criteria and completed steps stay fixed. Relay claims the replan before asking the model, so a restart during that call may exhaust the replan allowance. A stalled required branch terminates with a recorded failure.
5. The existing answer and verification paths check the composite result. A completed contribution means the response passed intake. Independent reviews remain model evidence, and the code-derived checks and external Laboratory grader keep their own authority.

Local workload controls use `TASK_TOKENS`, `TASK_TIMEOUT_SECONDS`, the operator's strength selection and the model gateway's hardware limits. The local conversation service reads four optional environment settings.

| Setting | Default | Range |
| --- | --- | --- |
| `RELAY_DYNAMIC_MAX_AGENTS` | 3 | 1–4 |
| `RELAY_DYNAMIC_MAX_PARALLEL` | 2 | 1–4, bounded by ready work and hardware |
| `RELAY_DYNAMIC_MAX_REPLANS` | 1 | 0–1 |
| `RELAY_DYNAMIC_INDEPENDENT_REVIEW` | 1 | 0 or 1 |

The adaptive conversation limits model calls to 24, including planning and corrections, on top of token and deadline limits. Parent and child calls use the same budget. Settings apply to new plans. Restore the previous operator settings to roll back the configured policy for new work. SQLite upgrades add the requested-mode marker in v16. For a binary rollback, restore a pre-upgrade SQLite snapshot using the existing recovery procedure. The Coordinator keeps its existing PostgreSQL schema.

## Compare strategies

The Laboratory accepts a typed strategy candidate with an explicit hypothesis and runs the baseline and candidate on paired development, fresh and regression queues. The comparison pins the model digest, Relay revision, constraints and resource budget. Changing the agent, parallelism, replanning or reviewer settings enables controlled ablations, including a one-agent arm. Candidate inputs stay with the local evaluator. Protected task keys and grading remain independent. A positive finding is offered for review and can be projected into the existing Laboratory. See the commands and admission criteria in [Dynamic Evaluation](DYNAMIC_EVALUATION.md).

On a shared project, choose an enrolled evaluator Worker, its installed model and a seed. The Worker runs the requested variant locally. The Coordinator records sanitized counts, mode actually observed, budget, hardware and revision. Its comparison shows matching conditions and coverage separately. An explicitly published lesson is available to authorized installations on the same project. Sharing a lesson or publishing a result never activates a candidate. Runtime policy changes use existing operator controls.

| Responsibility | Files |
| --- | --- |
| Proposal, compile and revision | [adaptive.py](../orchestration/adaptive.py) · [dynamic_workflow.py](../orchestration/dynamic_workflow.py) |
| Scheduling, checkpoints and resume | [conversation_runs.py](../backend/conversation_runs.py) · [conversations.py](../memory/conversations.py) |
| Strategy contract and evaluation | [strategy_contract.py](../strategy_contract.py) · [strategy.py](../lab/dynamic/strategy.py) |
| Local Worker and shared evidence | [worker_tasks.py](../relay_cluster/worker_tasks.py) · [shared.py](../relay_cluster/shared.py) · [transfer.py](../relay_cluster/transfer.py) |
| Existing plan and evaluation views | [plan.js](../frontend/plan.js) · [dynamic-evaluation.js](../frontend/dynamic-evaluation.js) · [cluster-peer.js](../frontend/cluster-peer.js) |

Engineering changes still go through the reviewed repository and broker workflows. Runtime graph proposals cannot add code or tools. Live model gains and generalization across machines require a comparable evaluation on each supported model and hardware class.
