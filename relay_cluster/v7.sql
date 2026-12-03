ALTER TABLE tasks DROP CONSTRAINT tasks_max_attempts_check;
ALTER TABLE tasks ADD CONSTRAINT tasks_max_attempts_check CHECK (
    max_attempts BETWEEN 1 AND 4 OR (kind='learning' AND max_attempts BETWEEN 5 AND 12)
);

ALTER TABLE learning_policies ADD COLUMN session_managed boolean NOT NULL DEFAULT false;

CREATE TABLE learning_sessions (
    id text PRIMARY KEY,
    project text NOT NULL REFERENCES learning_policies(project),
    worker text REFERENCES workers(id),
    profile text NOT NULL CHECK (profile IN ('light','balanced','dedicated')),
    idle_only boolean NOT NULL,
    auto_resume boolean NOT NULL,
    state text NOT NULL DEFAULT 'active' CHECK (state IN ('active','paused','stopped','complete','expired')),
    reason text,
    duration_seconds integer NOT NULL CHECK (duration_seconds BETWEEN 60 AND 28800),
    charged_ms bigint NOT NULL DEFAULT 0 CHECK (charged_ms BETWEEN 0 AND duration_seconds*1000),
    overhead_ms bigint NOT NULL DEFAULT 0 CHECK (overhead_ms BETWEEN 0 AND charged_ms),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL DEFAULT clock_timestamp()+interval '24 hours',
    ended_at timestamptz,
    UNIQUE (project, id)
);

CREATE UNIQUE INDEX learning_one_open_session ON learning_sessions(project) WHERE state IN ('active','paused');
CREATE INDEX learning_session_history ON learning_sessions(project, created_at DESC);

CREATE TABLE learning_session_attempts (
    project text NOT NULL,
    session text NOT NULL,
    task text NOT NULL,
    attempt integer NOT NULL CHECK (attempt > 0),
    worker text NOT NULL REFERENCES workers(id),
    experiment text NOT NULL,
    reserved_seconds integer NOT NULL CHECK (reserved_seconds > 0),
    reserved_tokens integer NOT NULL CHECK (reserved_tokens > 0),
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    deadline timestamptz NOT NULL,
    settled_ms integer CHECK (settled_ms BETWEEN 1 AND reserved_seconds*1000),
    reported_tokens integer CHECK (reported_tokens BETWEEN 0 AND reserved_tokens),
    outcome text,
    PRIMARY KEY (task, attempt),
    FOREIGN KEY (project, session) REFERENCES learning_sessions(project, id) ON DELETE CASCADE,
    FOREIGN KEY (project, experiment) REFERENCES learning_experiments(project, id)
);

CREATE INDEX learning_session_attempt_history ON learning_session_attempts(session);
