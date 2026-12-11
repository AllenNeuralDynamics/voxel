-- What the lab needs to copy the records: the id of this database, a counter that goes up on each change, the change
-- of each run, and the operations from windows. Plain SQL only, so the same tables can live in another database.
CREATE TABLE identity (
    database_id TEXT PRIMARY KEY
);

CREATE TABLE counters (
    name TEXT PRIMARY KEY,
    value INTEGER NOT NULL CHECK (value >= 0)
);

-- The runs kept before this migration get 1 change each, in the order they were written.
ALTER TABLE acquisitions ADD COLUMN change_seq INTEGER NOT NULL DEFAULT 0;
UPDATE acquisitions SET change_seq = (SELECT count(*) FROM acquisitions AS earlier WHERE earlier.rowid <= acquisitions.rowid);
INSERT INTO counters (name, value) VALUES ('changes', (SELECT count(*) FROM acquisitions));
CREATE UNIQUE INDEX acquisitions_change_seq ON acquisitions(change_seq) WHERE change_seq > 0;

-- 1 row per operation from a window: written when it starts, and again when it ends.
CREATE TABLE operations (
    seq INTEGER PRIMARY KEY,
    change_seq INTEGER NOT NULL,
    operator TEXT NOT NULL,
    method TEXT NOT NULL,
    path TEXT NOT NULL,
    body_json TEXT,
    started_at_us INTEGER NOT NULL,
    ended_at_us INTEGER,
    status INTEGER,
    result_json TEXT
);
CREATE UNIQUE INDEX operations_change_seq ON operations(change_seq);
