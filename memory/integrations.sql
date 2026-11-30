CREATE TABLE project_integrations (
    project TEXT NOT NULL REFERENCES projects(id),
    id TEXT NOT NULL,
    kind TEXT NOT NULL,
    config TEXT NOT NULL,
    revision INTEGER NOT NULL,
    epoch TEXT NOT NULL,
    enabled INTEGER NOT NULL CHECK(enabled IN (0, 1)),
    credential_ref TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(project, id)
) WITHOUT ROWID;
CREATE TABLE integration_approvals (
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL REFERENCES projects(id),
    integration TEXT NOT NULL,
    epoch TEXT NOT NULL,
    revision INTEGER NOT NULL,
    capability TEXT NOT NULL,
    effect TEXT NOT NULL,
    arguments TEXT NOT NULL,
    destinations TEXT NOT NULL,
    summary TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    result TEXT,
    error TEXT
);
CREATE INDEX integration_approvals_by_project ON integration_approvals(project, created_at DESC);
