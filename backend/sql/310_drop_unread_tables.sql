-- Sixteen tables of agg that nothing reads: no page, no route, no model (checked in the code, the views, the functions
-- and production's usage on 29 December 2026). The first nine held the indices, roles, similarities and club levels, now
-- worked out where they are shown; nothing writes the next five; the night's computations still wrote the last two, and
-- stop with this change. Their two views go with them: no statement names either.
-- No CASCADE: a reader forgotten here refuses the file instead of being dropped with it.
-- Not marked online: a table dropped takes its references with it, which locks the tables it refers to (core.players,
-- core.teams and seven more), so the services are stopped while it applies.
SET LOCAL lock_timeout = '3s';

-- The read API keeps reading meanwhile: every lock is taken together or not at all, without queueing (as 184 does). Taken
-- in turn, a read holding one of these tables and asking for another would wait on this file while it waits on the read,
-- and every read behind it would queue. Asked again every 50 ms; after 30 s of that, the ordinary requests below, 3 s each
-- at most.
DO $$
DECLARE
  attempts integer := 0;
BEGIN
  LOOP
    BEGIN
      LOCK TABLE core.players, core.teams, core.seasons, core.competitions, core.competition_seasons,
        agg.calc_runs, agg.power_runs, agg.cohorts,
        agg.team_index, agg.player_index, agg.player_role_scores, agg.cohort_distributions, agg.team_similar,
        agg.player_similar, agg.team_levels, agg.competition_strength, agg.team_squad_profile, agg.team_game_states,
        agg.player_award_ranking, agg.player_projections, agg.role_weights, agg.role_definitions,
        agg.player_opta_xmetrics, agg.player_power_roles IN ACCESS EXCLUSIVE MODE NOWAIT;
      EXIT;
    EXCEPTION WHEN lock_not_available THEN
      attempts := attempts + 1;
      EXIT WHEN attempts >= 600;
      PERFORM pg_sleep(0.05);
    END;
  END LOOP;
END
$$;

DROP VIEW api.player_opta_xmetrics, api.power_player_roles;

DROP TABLE agg.team_index, agg.player_index, agg.player_role_scores, agg.cohort_distributions, agg.team_similar,
  agg.player_similar, agg.team_levels, agg.competition_strength, agg.team_squad_profile;
DROP TABLE agg.team_game_states, agg.player_award_ranking, agg.player_projections, agg.role_weights, agg.role_definitions;
DROP TABLE agg.player_opta_xmetrics, agg.player_power_roles;
