CREATE TABLE integration_action_keys (
    project TEXT NOT NULL REFERENCES projects(id),
    integration TEXT NOT NULL,
    key_hash TEXT NOT NULL,
    scope_hash TEXT NOT NULL,
    approval TEXT NOT NULL REFERENCES integration_approvals(id),
    PRIMARY KEY(project, integration, key_hash)
) WITHOUT ROWID;
CREATE INDEX integration_keys_by_approval ON integration_action_keys(approval);
CREATE INDEX integration_approvals_by_effect
    ON integration_approvals(project, integration, capability, status, created_at DESC);
