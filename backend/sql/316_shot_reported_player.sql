-- vega:brief-lock
-- Preserve the scorer's text separately from the player's identity.
SET LOCAL lock_timeout = '3s';
ALTER TABLE core.shots ADD COLUMN reported_player_name text;
