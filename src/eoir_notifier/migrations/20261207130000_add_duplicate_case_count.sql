-- name: migrate-20261207130000-up
ALTER TABLE sheet_count ADD COLUMN duplicate_case_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE sheet_count ADD COLUMN overall_duplicate_case_count INTEGER NOT NULL DEFAULT 0;

-- name: migrate-20261207130000-down
ALTER TABLE sheet_count DROP COLUMN overall_duplicate_case_count;
ALTER TABLE sheet_count DROP COLUMN duplicate_case_count;
