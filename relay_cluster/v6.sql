ALTER TABLE tasks DROP CONSTRAINT tasks_kind_check;
ALTER TABLE tasks ADD CONSTRAINT tasks_kind_check CHECK (kind IN ('prompt','workflow','evaluation','fixture','learning'));

CREATE TABLE learning_policies (
    project text PRIMARY KEY REFERENCES projects(id),
    enabled boolean NOT NULL DEFAULT false,
    auto_promote boolean NOT NULL DEFAULT false,
    generation integer NOT NULL DEFAULT 0,
    champion text
);

CREATE TABLE learning_experiments (
    id text PRIMARY KEY,
    project text NOT NULL REFERENCES learning_policies(project),
    fingerprint text NOT NULL,
    model text NOT NULL,
    model_digest text NOT NULL,
    revision text NOT NULL,
    parent text REFERENCES learning_experiments(id),
    baseline jsonb NOT NULL,
    candidate jsonb NOT NULL,
    area text NOT NULL,
    hypothesis text NOT NULL,
    plan jsonb NOT NULL,
    state text NOT NULL DEFAULT 'running'
        CHECK (state IN ('running','failed','rejected','inconclusive','reviewable','promoted','rolled_back')),
    reason text,
    metrics jsonb,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (project, fingerprint),
    UNIQUE (project, id)
);

ALTER TABLE learning_policies ADD FOREIGN KEY (project, champion) REFERENCES learning_experiments(project, id);
CREATE UNIQUE INDEX learning_one_running ON learning_experiments(project) WHERE state='running';
CREATE INDEX learning_history ON learning_experiments(project, created_at DESC);

CREATE TABLE learning_batches (
    project text NOT NULL,
    experiment text NOT NULL,
    step smallint NOT NULL CHECK (step >= 0),
    task text NOT NULL UNIQUE,
    PRIMARY KEY (experiment, step),
    FOREIGN KEY (project, experiment) REFERENCES learning_experiments(project, id),
    FOREIGN KEY (project, task) REFERENCES tasks(project, id) ON DELETE CASCADE
);
