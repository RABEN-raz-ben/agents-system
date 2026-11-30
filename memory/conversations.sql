CREATE TABLE projects (
    id TEXT PRIMARY KEY NOT NULL,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE conversations (
    id TEXT PRIMARY KEY NOT NULL,
    project TEXT NOT NULL REFERENCES projects(id),
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX conversations_by_project ON conversations(project, created_at DESC, id DESC);
CREATE TABLE conversation_runs (
    sequence INTEGER PRIMARY KEY,
    id TEXT UNIQUE NOT NULL,
    conversation TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    mode TEXT NOT NULL CHECK(mode IN ('auto','direct','specialist','multi_agent','workflow')),
    status TEXT NOT NULL CHECK(status IN ('queued','running','completed','failed','cancelled','interrupted')),
    plan TEXT,
    result TEXT,
    error TEXT,
    usage TEXT NOT NULL,
    max_tokens INTEGER NOT NULL CHECK(max_tokens > 0),
    dispatches INTEGER NOT NULL CHECK(dispatches BETWEEN 1 AND 3),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(id, conversation)
);
CREATE INDEX conversation_runs_by_conversation ON conversation_runs(conversation, sequence DESC);
CREATE UNIQUE INDEX one_active_run_per_conversation ON conversation_runs(conversation)
    WHERE status IN ('queued','running');
CREATE TABLE conversation_messages (
    id INTEGER PRIMARY KEY,
    conversation TEXT NOT NULL,
    run_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('user','assistant')),
    content TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(run_id, role),
    FOREIGN KEY(run_id, conversation) REFERENCES conversation_runs(id, conversation) ON DELETE CASCADE
);
CREATE INDEX conversation_messages_order ON conversation_messages(conversation, id DESC);
CREATE TABLE conversation_run_steps (
    run_id TEXT NOT NULL REFERENCES conversation_runs(id) ON DELETE CASCADE,
    node_id TEXT NOT NULL,
    attempts INTEGER NOT NULL CHECK(attempts BETWEEN 1 AND 4),
    checkpoint TEXT,
    PRIMARY KEY(run_id, node_id)
) WITHOUT ROWID;
CREATE TABLE conversation_run_events (
    id INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES conversation_runs(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    detail TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX conversation_run_events_order ON conversation_run_events(run_id, id);
