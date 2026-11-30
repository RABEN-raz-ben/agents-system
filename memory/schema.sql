CREATE TABLE tasks (
    id TEXT PRIMARY KEY, project TEXT NOT NULL, prompt TEXT NOT NULL, status TEXT NOT NULL,
    result TEXT, error TEXT, usage TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX tasks_by_project ON tasks(project, created_at DESC);
CREATE TABLE events (
    id INTEGER PRIMARY KEY, task_id TEXT REFERENCES tasks(id) ON DELETE CASCADE NOT NULL,
    kind TEXT NOT NULL, detail TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX events_by_task ON events(task_id, id);
CREATE TABLE notes (
    id TEXT PRIMARY KEY, project TEXT NOT NULL, scope TEXT NOT NULL, owner TEXT NOT NULL,
    title TEXT NOT NULL, content TEXT NOT NULL, kind TEXT NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX notes_by_project ON notes(project, updated_at DESC);
CREATE TABLE note_terms (
    note_id TEXT REFERENCES notes(id) ON DELETE CASCADE NOT NULL,
    term TEXT NOT NULL, weight REAL NOT NULL, PRIMARY KEY(note_id, term)
) WITHOUT ROWID;
CREATE TABLE audit (
    id INTEGER PRIMARY KEY, actor TEXT NOT NULL, action TEXT NOT NULL,
    detail TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE approvals (
    id TEXT PRIMARY KEY, action TEXT NOT NULL, actor TEXT NOT NULL, project TEXT NOT NULL,
    path TEXT NOT NULL, fingerprint TEXT NOT NULL, status TEXT NOT NULL, reviewer TEXT,
    created_at TEXT NOT NULL, expires_at TEXT NOT NULL
);
