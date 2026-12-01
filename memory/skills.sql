CREATE TABLE reviewed_skills (
    owner TEXT NOT NULL,
    slug TEXT NOT NULL,
    generation INTEGER NOT NULL CHECK(generation>0),
    active_version INTEGER,
    PRIMARY KEY(owner,slug),
    FOREIGN KEY(owner,slug,active_version) REFERENCES reviewed_skill_versions(owner,slug,version)
) WITHOUT ROWID;
CREATE TABLE reviewed_skill_versions (
    owner TEXT NOT NULL,
    slug TEXT NOT NULL,
    version INTEGER NOT NULL CHECK(version>0),
    digest TEXT NOT NULL,
    definition TEXT NOT NULL,
    origin TEXT,
    validated INTEGER NOT NULL DEFAULT 0 CHECK(validated IN (0,1)),
    test_result TEXT,
    ever_enabled INTEGER NOT NULL DEFAULT 0 CHECK(ever_enabled IN (0,1)),
    PRIMARY KEY(owner,slug,version),
    FOREIGN KEY(owner,slug) REFERENCES reviewed_skills(owner,slug)
) WITHOUT ROWID;
