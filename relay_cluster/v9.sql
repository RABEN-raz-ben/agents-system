CREATE TABLE learning_case_proposals (
    id text PRIMARY KEY,
    project text NOT NULL REFERENCES projects(id),
    version integer NOT NULL CHECK (version >= 1),
    fingerprint text NOT NULL,
    descriptor jsonb NOT NULL,
    novelty text NOT NULL CHECK (novelty IN ('new_input','proposed_structure')),
    source text NOT NULL CHECK (source IN ('operator','relay','model')),
    experiment_id text,
    gap_family integer CHECK (gap_family BETWEEN 1 AND 30),
    model_digest text,
    assistance_task text UNIQUE,
    state text NOT NULL DEFAULT 'proposed' CHECK (state IN ('proposed','validated','approved','rejected')),
    validation jsonb,
    reason text,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (project,fingerprint),
    FOREIGN KEY (project,experiment_id) REFERENCES learning_experiments(project,id),
    FOREIGN KEY (project,assistance_task) REFERENCES tasks(project,id)
);
CREATE INDEX learning_proposal_history ON learning_case_proposals(project,created_at DESC);
