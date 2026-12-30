-- vega:brief-lock
-- Preserve the scorer's text separately from the player's identity.
SET LOCAL lock_timeout = '3s';
-- A report can be rechecked when a conflicting action is published later.
-- Leave the flag NULL for text from the shot itself, including both legacy and live shots.
-- An unlinked actor's source key guards the name against reassignment. Never expose it as a profile.
ALTER TABLE core.shots ADD COLUMN reported_player_name text, ADD COLUMN reviewed_scorer boolean,
    ADD COLUMN reported_player_key text;
