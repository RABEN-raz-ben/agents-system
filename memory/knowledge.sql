CREATE TABLE project_memory (
    id TEXT PRIMARY KEY NOT NULL,
    project TEXT NOT NULL REFERENCES projects(id),
    category TEXT NOT NULL,
    trust TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('active','stale')),
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    evidence_key TEXT NOT NULL,
    normalized_key TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    locator TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    source_detail TEXT NOT NULL DEFAULT '{}',
    source_missing INTEGER NOT NULL DEFAULT 0 CHECK(source_missing IN (0,1)),
    model_context INTEGER NOT NULL CHECK(model_context IN (0,1)),
    revision INTEGER NOT NULL CHECK(revision>0),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX project_memory_by_project ON project_memory(project,status,updated_at DESC,id);
CREATE INDEX project_memory_conflicts ON project_memory(project,category,normalized_key,status);
CREATE UNIQUE INDEX project_memory_derived ON project_memory(project,source_kind,locator,category)
    WHERE source_kind IN ('repository','run');
CREATE TABLE project_memory_versions (
    memory_id TEXT NOT NULL REFERENCES project_memory(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    snapshot TEXT NOT NULL,
    PRIMARY KEY(memory_id,revision)
) WITHOUT ROWID;
CREATE TABLE project_memory_chunks (
    memory_id TEXT NOT NULL REFERENCES project_memory(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    label TEXT NOT NULL,
    excerpt TEXT NOT NULL,
    terms TEXT NOT NULL,
    fingerprint TEXT NOT NULL UNIQUE,
    PRIMARY KEY(memory_id,position)
) WITHOUT ROWID;
CREATE TABLE project_memory_vectors (
    fingerprint TEXT NOT NULL REFERENCES project_memory_chunks(fingerprint) ON DELETE CASCADE,
    model_key TEXT NOT NULL,
    vector BLOB NOT NULL,
    cached_at TEXT NOT NULL,
    PRIMARY KEY(fingerprint,model_key)
) WITHOUT ROWID;
CREATE INDEX project_memory_vector_age ON project_memory_vectors(cached_at DESC);
CREATE TABLE project_repository_memory (
    project TEXT PRIMARY KEY NOT NULL REFERENCES projects(id),
    revision TEXT NOT NULL,
    model_context INTEGER NOT NULL CHECK(model_context IN (0,1)),
    dirty INTEGER NOT NULL CHECK(dirty IN (0,1)),
    updated_at TEXT NOT NULL
) WITHOUT ROWID;
CREATE TABLE project_repository_exclusions (
    project TEXT NOT NULL REFERENCES projects(id),
    path TEXT NOT NULL,
    PRIMARY KEY(project,path)
) WITHOUT ROWID;
CREATE TABLE conversation_compactions (
    conversation TEXT PRIMARY KEY NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    cursor INTEGER NOT NULL,
    excerpts TEXT NOT NULL,
    updated_at TEXT NOT NULL
) WITHOUT ROWID;
