CREATE TABLE learning_runtime_policies (
    project text NOT NULL,
    id text NOT NULL,
    experiment text NOT NULL,
    version smallint NOT NULL CHECK (version = 1),
    scope_key text NOT NULL,
    scope jsonb NOT NULL,
    baseline jsonb NOT NULL,
    candidate jsonb NOT NULL,
    evidence jsonb NOT NULL,
    review_digest text NOT NULL,
    previous text,
    state text NOT NULL DEFAULT 'pending'
        CHECK (state IN ('pending','active','superseded','rolled_back','revoked','restore_hold')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    approved_at timestamptz,
    PRIMARY KEY (project,id),
    UNIQUE (project,review_digest),
    FOREIGN KEY (project,experiment) REFERENCES learning_experiments(project,id),
    FOREIGN KEY (project,previous) REFERENCES learning_runtime_policies(project,id)
);

CREATE UNIQUE INDEX learning_runtime_per_scope
    ON learning_runtime_policies(project,scope_key) WHERE state='active';
CREATE UNIQUE INDEX learning_runtime_candidate_receipt
    ON learning_runtime_policies(project,(evidence->>'candidate_digest'));

ALTER TABLE tasks ADD COLUMN runtime_policy jsonb;
