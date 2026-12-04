# git-delivery
Version: 1
Description: Prepare a scoped, revision-bound Git handoff for operator review.

Read the target branch, HEAD and task diff. Select explicit files, inspect their contents for credentials and transient artifacts, and preserve unrelated work and the operator's index. Connect the task, observed checks, known limitations and selected diff. Review the exact source hashes again before a local commit. Changed HEAD or selected contents require a fresh review.

A handoff grants no publication rights. External actions require separate approval for the exact target, effects and automatic deployments. After an uncertain write inspect remote state through the reviewed reconciliation operation before proposing any retry.
