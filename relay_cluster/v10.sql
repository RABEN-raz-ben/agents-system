CREATE TABLE personal_learning_controllers (
    project text PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
    worker_id text NOT NULL REFERENCES workers(id) ON DELETE CASCADE,
    running boolean NOT NULL,
    last_check_at timestamptz NOT NULL
);

CREATE TABLE learning_quota_resets (
    project text NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    day date NOT NULL,
    reservation_offset bigint NOT NULL CHECK (reservation_offset > 0),
    PRIMARY KEY (project, day)
);
