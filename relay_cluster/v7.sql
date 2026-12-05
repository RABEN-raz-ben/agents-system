ALTER TABLE learning_policies
    ADD COLUMN adaptive_enabled boolean NOT NULL DEFAULT false,
    ADD COLUMN adaptive_wait text,
    ADD COLUMN changed_paths jsonb NOT NULL DEFAULT '[]'::jsonb;

ALTER TABLE tasks
    ADD COLUMN learning_attempt_started_at timestamptz,
    ADD COLUMN learning_grading boolean NOT NULL DEFAULT false;
