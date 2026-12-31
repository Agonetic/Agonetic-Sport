-- vega:brief-lock
-- Preserve an explicit Opta start contradicted by a positive substitute arrival.
-- The two files can arrive on different nights. Older observations remain unknown.
SET LOCAL lock_timeout = '3s';

ALTER TABLE core.opta_lineup_details ADD COLUMN disputed_starter boolean;
