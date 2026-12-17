-- name: migrate-20261216120000-up
-- the notifier caches lookups itself; there is no eoir-api cache to bypass
ALTER TABLE run DROP COLUMN refresh;

-- name: migrate-20261216120000-down
ALTER TABLE run ADD COLUMN refresh INTEGER NOT NULL DEFAULT 0;
