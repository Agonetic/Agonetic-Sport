-- vega:brief-lock
-- Future imports retain the shot clock the provider actually supplied. Older
-- attempts and reports that only give a minute must not look like second zero.
SET LOCAL lock_timeout = '3s';
ALTER TABLE core.shots ADD COLUMN second smallint;
