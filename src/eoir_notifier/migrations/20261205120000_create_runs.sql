-- name: migrate-20261205120000-up
-- Timestamps are ISO 8601 UTC. No case data, names or addresses.
CREATE TABLE run (
    id INTEGER PRIMARY KEY,
    task_id TEXT UNIQUE, -- queue task id; NULL for CLI runs
    trigger TEXT NOT NULL, -- schedule | manual
    schedule_name TEXT,
    mode TEXT NOT NULL, -- normal | dry_run | silent
    refresh INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'queued', -- queued | running | completed | failed | cancelled
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    error_type TEXT, -- exception class of a failure outside any sheet
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT
);
CREATE INDEX run_created_at ON run (created_at);

CREATE TABLE sheet_run (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES run (id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    sheet_key TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending', -- pending | emailed | done | failed | skipped | cancelled
    skip_reason TEXT,
    cases_total INTEGER,
    cases_done INTEGER NOT NULL DEFAULT 0,
    n_changes INTEGER,
    n_errors INTEGER,
    emails_sent INTEGER NOT NULL DEFAULT 0,
    error_type TEXT, -- exception class only
    started_at TEXT,
    finished_at TEXT,
    UNIQUE (run_id, sheet_key)
);

CREATE TABLE delivery (
    sheet_run_id INTEGER NOT NULL REFERENCES sheet_run (id) ON DELETE CASCADE,
    recipient_row INTEGER NOT NULL,
    sent_at TEXT NOT NULL,
    PRIMARY KEY (sheet_run_id, recipient_row)
);

CREATE TABLE sheet_count (
    sheet_key TEXT PRIMARY KEY,
    case_count INTEGER NOT NULL,
    recipient_count INTEGER NOT NULL,
    counted_at TEXT NOT NULL
);

CREATE TABLE schedule_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    paused INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
INSERT INTO schedule_state (id, paused, updated_at)
VALUES (1, 0, strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));

-- name: migrate-20261205120000-down
DROP TABLE schedule_state;
DROP TABLE sheet_count;
DROP TABLE delivery;
DROP TABLE sheet_run;
DROP TABLE run;
