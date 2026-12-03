CREATE SCHEMA IF NOT EXISTS relay_cluster;
SET LOCAL search_path TO relay_cluster, pg_catalog;

CREATE TABLE IF NOT EXISTS schema_version (
    version integer PRIMARY KEY CHECK (version > 0)
);

CREATE TABLE IF NOT EXISTS cluster_policy (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    daily_tokens integer NOT NULL CHECK (daily_tokens BETWEEN 1 AND 10000000)
);

CREATE TABLE IF NOT EXISTS projects (
    id text PRIMARY KEY,
    daily_tokens integer NOT NULL CHECK (daily_tokens BETWEEN 1 AND 10000000)
);

CREATE TABLE IF NOT EXISTS workers (
    id text PRIMARY KEY,
    credential_hash text NOT NULL,
    active boolean NOT NULL DEFAULT true,
    kinds text[] NOT NULL,
    max_parallel integer NOT NULL CHECK (max_parallel BETWEEN 1 AND 4),
    max_tokens integer NOT NULL CHECK (max_tokens BETWEEN 1 AND 96000),
    last_seen timestamptz,
    hardware jsonb NOT NULL DEFAULT '{}',
    models jsonb NOT NULL DEFAULT '[]',
    revision text
);

CREATE TABLE IF NOT EXISTS memberships (
    worker_id text REFERENCES workers(id),
    project text REFERENCES projects(id),
    PRIMARY KEY (worker_id, project)
);

CREATE TABLE IF NOT EXISTS tasks (
    id text PRIMARY KEY,
    project text NOT NULL REFERENCES projects(id),
    request_key text NOT NULL,
    request_hash text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('prompt','evaluation','fixture')),
    payload jsonb NOT NULL,
    requirements jsonb NOT NULL,
    status text NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued','leased','succeeded','failed','cancelled')),
    max_attempts integer NOT NULL CHECK (max_attempts BETWEEN 1 AND 4),
    max_tokens integer NOT NULL CHECK (max_tokens BETWEEN 1 AND 96000),
    timeout_seconds integer NOT NULL CHECK (timeout_seconds BETWEEN 5 AND 900),
    attempt integer NOT NULL DEFAULT 0,
    worker_id text REFERENCES workers(id),
    selected_model jsonb,
    lease_hash text,
    lease_until timestamptz,
    attempt_deadline timestamptz,
    checkpoint jsonb,
    result jsonb,
    terminal_hash text,
    error text,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    available_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (project, request_key),
    UNIQUE (project, id)
);

CREATE INDEX IF NOT EXISTS tasks_runnable ON tasks (project, available_at, created_at) WHERE status = 'queued';
CREATE INDEX IF NOT EXISTS tasks_leased ON tasks (lease_until) WHERE status = 'leased';
CREATE INDEX IF NOT EXISTS tasks_worker ON tasks (worker_id) WHERE status = 'leased';

CREATE TABLE IF NOT EXISTS task_dependencies (
    project text NOT NULL,
    task_id text NOT NULL,
    requires_id text NOT NULL,
    PRIMARY KEY (task_id, requires_id),
    FOREIGN KEY (project, task_id) REFERENCES tasks(project, id) ON DELETE CASCADE,
    FOREIGN KEY (project, requires_id) REFERENCES tasks(project, id)
);

CREATE INDEX IF NOT EXISTS dependencies_upstream ON task_dependencies (requires_id);

CREATE TABLE IF NOT EXISTS daily_usage (
    day date NOT NULL,
    scope text NOT NULL,
    reserved_tokens bigint NOT NULL CHECK (reserved_tokens >= 0),
    PRIMARY KEY (day, scope)
);

CREATE TABLE IF NOT EXISTS audit (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    action text NOT NULL,
    worker_id text,
    project text,
    task_id text,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX IF NOT EXISTS audit_created ON audit(created_at);
