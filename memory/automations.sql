CREATE TABLE automation_settings (
    id INTEGER PRIMARY KEY CHECK(id=1),
    enabled INTEGER NOT NULL CHECK(enabled IN (0,1))
);
INSERT INTO automation_settings(id,enabled) VALUES(1,1);

CREATE TABLE automation_schedules (
    id TEXT PRIMARY KEY NOT NULL,
    project TEXT NOT NULL REFERENCES projects(id),
    title TEXT NOT NULL,
    spec TEXT NOT NULL,
    spec_hash TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('enabled','paused','expired')),
    next_due TEXT,
    expires_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(project,spec_hash)
);
CREATE INDEX automation_schedules_project ON automation_schedules(project,created_at DESC,id);
CREATE INDEX automation_schedules_due ON automation_schedules(status,next_due,id);

CREATE TABLE automation_runs (
    sequence INTEGER PRIMARY KEY,
    id TEXT UNIQUE NOT NULL,
    schedule_id TEXT NOT NULL REFERENCES automation_schedules(id),
    occurrence TEXT NOT NULL,
    source TEXT NOT NULL CHECK(source IN ('scheduled','manual','event')),
    scheduled_for TEXT NOT NULL,
    event TEXT,
    status TEXT NOT NULL CHECK(status IN ('queued','running','completed','failed','cancelled','expired','skipped','uncertain')),
    available_at TEXT NOT NULL,
    started_at TEXT,
    deadline_at TEXT,
    cancel_reason TEXT,
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(schedule_id,occurrence)
);
CREATE UNIQUE INDEX one_automation_run_per_schedule ON automation_runs(schedule_id)
    WHERE status IN ('queued','running');
CREATE INDEX automation_runs_ready ON automation_runs(status,available_at,sequence);
CREATE INDEX automation_runs_history ON automation_runs(schedule_id,sequence DESC);

CREATE TABLE automation_run_steps (
    run_id TEXT NOT NULL REFERENCES automation_runs(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    step_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','running','completed','failed','skipped','uncertain')),
    replay_safe INTEGER NOT NULL CHECK(replay_safe IN (0,1)),
    attempts INTEGER NOT NULL CHECK(attempts>=0),
    result TEXT,
    error TEXT,
    started_at TEXT,
    finished_at TEXT,
    PRIMARY KEY(run_id,position),
    UNIQUE(run_id,step_id)
) WITHOUT ROWID;

CREATE TABLE automation_notices (
    id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT UNIQUE NOT NULL REFERENCES automation_runs(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at TEXT NOT NULL,
    read_at TEXT
);
CREATE INDEX automation_notices_recent ON automation_notices(created_at DESC,id);

CREATE TABLE automation_delivery_keys (
    sequence INTEGER PRIMARY KEY,
    schedule_id TEXT NOT NULL REFERENCES automation_schedules(id),
    source TEXT NOT NULL CHECK(source IN ('manual','event')),
    event_key TEXT NOT NULL,
    run_id TEXT,
    received_at TEXT NOT NULL,
    UNIQUE(schedule_id,source,event_key)
);
CREATE INDEX automation_delivery_history ON automation_delivery_keys(schedule_id,sequence DESC);

CREATE TABLE automation_webhooks (
    schedule_id TEXT PRIMARY KEY NOT NULL REFERENCES automation_schedules(id),
    key_ref TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>0)
) WITHOUT ROWID;
