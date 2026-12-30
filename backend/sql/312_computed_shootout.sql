-- vega:brief-lock
-- Remember precisely the last score calculated from the kicks. A result entered
-- by a provider or corrected later must survive a replay of the same file.
SET LOCAL lock_timeout = '3s';
ALTER TABLE core.matches ADD COLUMN computed_shootout smallint[];
