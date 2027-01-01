-- vega:brief-lock
-- Leave earlier predictions untouched. Their shots also have a null version.
SET LOCAL lock_timeout = '3s';

ALTER TABLE agg.shot_xg ADD COLUMN shot_version uuid;
