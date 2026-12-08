-- name: migrate-20261207120000-up
-- a failed attempt at a sheet, kept when the sheet is retried
CREATE TABLE sheet_attempt (
    id INTEGER PRIMARY KEY,
    sheet_run_id INTEGER NOT NULL REFERENCES sheet_run (id) ON DELETE CASCADE,
    error_type TEXT,
    cases_done INTEGER NOT NULL,
    started_at TEXT,
    finished_at TEXT
);
CREATE INDEX sheet_attempt_sheet_run_id ON sheet_attempt (sheet_run_id);

-- seconds spent failed before retries; not part of the run's duration
ALTER TABLE run ADD COLUMN idle_seconds REAL NOT NULL DEFAULT 0;

-- name: migrate-20261207120000-down
ALTER TABLE run DROP COLUMN idle_seconds;
DROP TABLE sheet_attempt;
