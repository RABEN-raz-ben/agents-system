CREATE TABLE cluster_identity (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    id text NOT NULL CHECK (id ~ '^[a-f0-9]{32}$')
);
INSERT INTO cluster_identity(id) VALUES (replace(gen_random_uuid()::text, '-', ''));

CREATE TABLE cluster_members (
    id text PRIMARY KEY,
    worker_id text NOT NULL UNIQUE REFERENCES workers(id),
    credential_hash text NOT NULL,
    permissions text[] NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    revoked_at timestamptz
);

CREATE TABLE cluster_member_projects (
    member_id text NOT NULL REFERENCES cluster_members(id),
    project text NOT NULL REFERENCES projects(id),
    PRIMARY KEY (member_id, project)
);

CREATE TABLE cluster_invitations (
    code_hash text PRIMARY KEY,
    member_id text NOT NULL,
    worker_id text NOT NULL,
    projects text[] NOT NULL,
    permissions text[] NOT NULL,
    kinds text[] NOT NULL,
    max_parallel integer NOT NULL,
    max_tokens integer NOT NULL,
    expires_at timestamptz NOT NULL,
    redeemed_at timestamptz,
    revoked_at timestamptz
);
CREATE INDEX cluster_invitations_expiry ON cluster_invitations(expires_at);

CREATE TABLE cluster_member_tasks (
    task_id text PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
    member_id text NOT NULL REFERENCES cluster_members(id)
);

CREATE TABLE cluster_evaluation_submissions (
    project text NOT NULL REFERENCES projects(id),
    id text NOT NULL,
    member_id text NOT NULL REFERENCES cluster_members(id),
    digest text NOT NULL,
    body jsonb,
    submitted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    published_at timestamptz,
    PRIMARY KEY(project, id)
);
CREATE INDEX cluster_evaluation_submissions_pending
    ON cluster_evaluation_submissions(project, submitted_at DESC) WHERE published_at IS NULL;
