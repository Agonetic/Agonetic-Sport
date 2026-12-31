-- vega:brief-lock
-- Only revisit an inferred extra-time result on a shared fixture while both
-- the regulation and extra-time scores still match what we calculated.
SET LOCAL lock_timeout = '3s';
ALTER TABLE core.matches ADD COLUMN computed_extra_time smallint[];
