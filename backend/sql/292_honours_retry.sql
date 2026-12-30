-- vega:brief-lock
-- A failed read does not advance the last successful check or rewrite any saved titles.
SET LOCAL lock_timeout = '3s';
ALTER TABLE core.players ADD COLUMN honours_retry_at timestamptz;
