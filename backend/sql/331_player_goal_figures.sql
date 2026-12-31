-- vega:brief-lock
-- A scorer can lack an appearance, so a player correction has no match key to start with.
SET LOCAL lock_timeout = '3s';

CREATE INDEX opta_goal_figures_player ON ops.opta_goal_figures (player_id);
