CREATE TABLE engineering_conversation_runs (
    run_id TEXT PRIMARY KEY NOT NULL REFERENCES conversation_runs(id) ON DELETE CASCADE
) WITHOUT ROWID;
