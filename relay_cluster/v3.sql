CREATE TABLE control_users (
    id text PRIMARY KEY,
    credential_hash text UNIQUE CHECK (credential_hash ~ '^[a-f0-9]{64}$'),
    permissions text[] NOT NULL CHECK (
        'read' = ANY(permissions) AND permissions <@ ARRAY['read', 'submit', 'share']
    ),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    revoked_at timestamptz
);

CREATE TABLE control_user_projects (
    user_id text NOT NULL REFERENCES control_users(id),
    project text NOT NULL REFERENCES projects(id),
    PRIMARY KEY (user_id, project)
);

ALTER TABLE cluster_member_tasks
    ALTER COLUMN member_id DROP NOT NULL,
    ADD COLUMN control_user_id text REFERENCES control_users(id),
    ADD CHECK (num_nonnulls(member_id, control_user_id) = 1);

ALTER TABLE cluster_evaluation_submissions
    ALTER COLUMN member_id DROP NOT NULL,
    ADD COLUMN control_user_id text REFERENCES control_users(id),
    ADD CHECK (num_nonnulls(member_id, control_user_id) = 1);

ALTER TABLE audit ADD COLUMN control_user_id text REFERENCES control_users(id);
