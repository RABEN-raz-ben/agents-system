CREATE TABLE skill_run_receipts (
    id TEXT PRIMARY KEY NOT NULL,
    project TEXT NOT NULL REFERENCES projects(id),
    actor TEXT NOT NULL,
    scope TEXT NOT NULL CHECK(scope IN ('project','global')),
    slug TEXT NOT NULL,
    version INTEGER NOT NULL CHECK(version>0),
    generation INTEGER NOT NULL CHECK(generation>0),
    digest TEXT NOT NULL,
    input_sha256 TEXT NOT NULL,
    result_sha256 TEXT NOT NULL,
    step_count INTEGER NOT NULL CHECK(step_count>0),
    created_at TEXT NOT NULL
);
CREATE INDEX skill_runs_by_project ON skill_run_receipts(project,created_at DESC,id);
