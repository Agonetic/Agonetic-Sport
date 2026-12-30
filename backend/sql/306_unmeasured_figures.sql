-- 30 Dec 2026 (docs/audits/2026-12-30/FAILURE_MODES_UNMEASURED_FIGURES.md). PannaData writes 0 where it never measured: since
-- 2021, the xG, the xA and every advanced figure of some 1,200 matches, a third of the European ones of this season. Read as
-- measures, they lowered the averages of their clubs and players, and weighed on the forecasts. The import now leaves such
-- figures missing (backend/vega/panna/unmeasured.py): this gives the rows written before it the same reading.
-- No mark: these rows are the worker's too, which waits.
SET LOCAL lock_timeout = '3s';

-- The import's evidence, on the players the base knows: nobody plays football without a pass, and these tried fewer than they
-- are. It is asked of those who stayed 45 minutes, since the base may know three of them only. Where it knows none, as in some
-- African ties, the teams tell it (XG-10): both at 0, no count of their shots that says there were none, and no pass known.
-- A match repaired has neither minutes, passes nor xG left here: a second run writes nothing.
CREATE TEMP TABLE unmeasured ON COMMIT DROP AS
SELECT found.season_id, found.match_id, m.competition_season_id, m.home_team_id, m.away_team_id,
  -- Where another provider gives the match, its figures are not the source's.
  alone AND NOT EXISTS (SELECT 1 FROM ops.family_provenance f
                        WHERE f.match_id = m.id AND f.family = 'player_stats' AND f.provider <> 'opta') AS players,
  alone AND NOT EXISTS (SELECT 1 FROM ops.family_provenance f
                        WHERE f.match_id = m.id AND f.family = 'team_stats' AND f.provider <> 'opta') AS teams
FROM core.seasons s
CROSS JOIN LATERAL (
  SELECT x.season_id, x.match_id
  FROM core.opta_player_xmetrics x
  WHERE x.season_id = s.id
  GROUP BY x.season_id, x.match_id
  HAVING sum(x.passes_attempted) < count(x.passes_attempted) FILTER (WHERE x.minutes >= 45)
  UNION
  SELECT t.season_id, t.match_id
  FROM core.team_match_stats t
  WHERE t.season_id = s.id AND t.period = 'all'
  GROUP BY t.season_id, t.match_id
  HAVING max(t.xg) = 0 AND count(*) FILTER (WHERE t.total_shots = 0) < 2
    AND NOT EXISTS (SELECT 1 FROM core.opta_player_xmetrics x
                    WHERE x.season_id = t.season_id AND x.match_id = t.match_id AND x.passes_attempted > 0)
    AND NOT EXISTS (SELECT 1 FROM ops.family_provenance f
                    WHERE f.match_id = t.match_id AND f.family = 'team_stats' AND f.provider <> 'opta')
) found
JOIN core.matches m ON m.id = found.match_id AND m.season_id = found.season_id
CROSS JOIN LATERAL (
  SELECT NOT EXISTS (SELECT 1 FROM core.provider_ids p
                     WHERE p.entity_type = 'match' AND p.provider = 'pitchapi' AND p.is_current AND p.entity_id = m.id) AS alone
) source;
ANALYZE unmeasured;

UPDATE core.opta_player_xmetrics x
SET minutes = NULL, xg = NULL, npxg = NULL, xgot = NULL, xa = NULL, ibox_xg = NULL, obox_xg = NULL, goals_minus_xg = NULL,
    npg_minus_npxg = NULL, goals_minus_xgot = NULL, placement_added = NULL, xgot_placement = NULL, targeting = NULL,
    gsaa = NULL, gsaa_per90 = NULL, xgot_faced = NULL, goals_conceded = NULL, passes_attempted = NULL,
    passes_completed = NULL, sum_xpass = NULL, xpass_overperformance = NULL, xpass_avg = NULL, key_passes = NULL,
    assists = NULL, shots = NULL, shots_on_target = NULL, goals = NULL, penalty_goals = NULL, ibox_goals = NULL,
    obox_goals = NULL, chains_involved = NULL, chain_actions = NULL, successful_chains = NULL, chain_goals = NULL,
    chain_starts = NULL, chain_xg = NULL, aerial_woe = NULL, aerial_poss_woe = NULL, takeon_woe = NULL,
    tackle_poss_woe = NULL, containment_woe = NULL, updated_at = now()
FROM unmeasured u
WHERE x.season_id = u.season_id AND x.match_id = u.match_id AND num_nonnulls(x.minutes, x.xg, x.passes_attempted) > 0;

-- What the import copied from there: the players' figures, and the teams', summed. The goals, the assists and the minutes
-- played come from elsewhere and stay.
UPDATE core.player_match_stats s
SET xg = NULL, npxg = NULL, xgot = NULL, xa = NULL, goals_prevented = NULL, xgot_faced = NULL, updated_at = now()
FROM unmeasured u
WHERE u.players AND s.season_id = u.season_id AND s.match_id = u.match_id
  AND num_nonnulls(s.xg, s.npxg, s.xgot, s.xa, s.goals_prevented, s.xgot_faced) > 0;

UPDATE core.team_match_stats t
SET xg = NULL, npxg = NULL, xgot = NULL, updated_at = now()
FROM unmeasured u
WHERE u.teams AND t.season_id = u.season_id AND t.match_id = u.match_id AND t.period = 'all'
  AND num_nonnulls(t.xg, t.npxg, t.xgot) > 0;

-- What follows from them, asked as the import asks it (_publish_matches_tx): the match's version, both clubs' season, and
-- here each player's season too. Never the whole edition: an old one's table can hold clubs whose matches are gone.
UPDATE core.matches m SET revision = m.revision + 1, updated_at = now()
FROM unmeasured u
WHERE m.id = u.match_id AND m.season_id = u.season_id AND (u.players OR u.teams);

INSERT INTO ops.dirty_scopes AS d (scope_kind, player_id, team_id, competition_season_id)
SELECT 'team_season'::ops.scope_kind, NULL::integer, club.id, u.competition_season_id
FROM unmeasured u
CROSS JOIN LATERAL (VALUES (u.home_team_id), (u.away_team_id)) AS club(id)
WHERE (u.players OR u.teams) AND u.competition_season_id IS NOT NULL AND club.id IS NOT NULL
GROUP BY club.id, u.competition_season_id
UNION ALL
SELECT 'player_season', s.player_id, s.team_id, u.competition_season_id
FROM unmeasured u
JOIN core.player_match_stats s ON s.season_id = u.season_id AND s.match_id = u.match_id
WHERE u.players AND u.competition_season_id IS NOT NULL AND s.team_id IS NOT NULL
GROUP BY s.player_id, s.team_id, u.competition_season_id
ON CONFLICT (scope_kind, player_id, team_id, competition_season_id, cohort_id)
DO UPDATE SET revision = d.revision + 1, queued_at = now();

INSERT INTO ops.resource_versions AS v (resource_kind, resource_id)
SELECT 'home'::ops.resource_kind, 1 FROM unmeasured u WHERE u.players OR u.teams
UNION
SELECT 'match', u.match_id FROM unmeasured u WHERE u.players OR u.teams
UNION
SELECT 'competition_season', u.competition_season_id FROM unmeasured u
WHERE (u.players OR u.teams) AND u.competition_season_id IS NOT NULL
UNION
SELECT 'player', s.player_id FROM unmeasured u
JOIN core.player_match_stats s ON s.season_id = u.season_id AND s.match_id = u.match_id WHERE u.players
ON CONFLICT (resource_kind, resource_id) DO UPDATE SET version = v.version + 1, updated_at = now();

-- The peers a performance is ranked among (203). A player without a shot has an xG of 0 where his match has an xG, as
-- api.player_appearances gives it, and only there: of a match it knows by its goals, the source counts 0 shot for the man
-- who set one up. Nothing else of the view changes. Last, because the API reads it.
CREATE OR REPLACE VIEW agg.performance_values AS
SELECT s.season_id, s.match_id, s.player_id, m.competition_season_id,
  coalesce(core.position_group(coalesce(s.position_id, lp.position_id)::integer),
           CASE WHEN s.saves > 0 THEN 'G' ELSE 'F' END) AS profile_group,
  s.minutes_played AS minutes, v.metric, v.value
FROM core.player_match_stats s
JOIN core.matches m ON m.id = s.match_id AND m.season_id = s.season_id
LEFT JOIN core.lineup_players lp ON lp.season_id = s.season_id AND lp.match_id = s.match_id AND lp.player_id = s.player_id
LEFT JOIN agg.match_zeros z ON z.season_id = s.season_id AND z.match_id = s.match_id
CROSS JOIN LATERAL (SELECT
  nullif(nullif(nullif(s.xg::numeric::float8, 'NaN'), 'Infinity'), '-Infinity') AS xg_raw,
  nullif(nullif(nullif(s.goals_prevented::numeric::float8, 'NaN'), 'Infinity'), '-Infinity') AS gp_raw,
  (s.touches IS NOT NULL) AS measured) f
CROSS JOIN LATERAL (SELECT
  coalesce(f.xg_raw, CASE WHEN z.xg AND (s.total_shots = 0 OR (f.measured AND s.total_shots IS NULL)) THEN 0::float8 END) AS xg,
  coalesce(s.total_shots::float8, CASE WHEN f.measured AND z.total_shots THEN 0::float8 END) AS total_shots,
  coalesce(s.shots_on_target::float8, CASE WHEN s.total_shots = 0 OR (f.measured AND z.shots_on_target) THEN 0::float8 END) AS shots_on_target,
  coalesce(s.touches_opp_box::float8, CASE WHEN f.measured AND z.touches_opp_box THEN 0::float8 END) AS touches_opp_box,
  coalesce(s.chances_created::float8, CASE WHEN f.measured AND z.chances_created THEN 0::float8 END) AS chances_created,
  coalesce(s.dribbles_succeeded::float8, CASE WHEN f.measured AND z.dribbles_succeeded THEN 0::float8 END) AS dribbles_succeeded,
  coalesce(s.passes_into_final_third::float8, CASE WHEN f.measured AND z.passes_into_final_third THEN 0::float8 END) AS passes_into_final_third,
  coalesce(s.shot_blocks::float8, CASE WHEN f.measured AND z.shot_blocks THEN 0::float8 END) AS shot_blocks,
  coalesce(s.duels_won::float8, CASE WHEN f.measured AND z.duels_won THEN 0::float8 END) AS duels_won,
  coalesce(s.duels_lost::float8, CASE WHEN f.measured AND z.duels_lost THEN 0::float8 END) AS duels_lost,
  coalesce(f.gp_raw, CASE WHEN f.measured AND lp.position_id = 11 AND coalesce(s.saves, 0) = 0 AND coalesce(s.goals_conceded, 0) = 0 AND z.goals_prevented THEN 0::float8 END) AS goals_prevented) r
CROSS JOIN LATERAL (VALUES
  ('appearances', 1::float8),
  ('xg', r.xg),
  ('shots', r.total_shots),
  ('shots_on_target', r.shots_on_target),
  ('touches_box', r.touches_opp_box),
  ('chances_created', r.chances_created),
  ('dribbles', r.dribbles_succeeded),
  ('touches', s.touches::float8),
  ('passes_accurate', s.accurate_passes::float8),
  ('pass_accuracy', CASE WHEN s.accurate_passes_total >= 10 THEN s.accurate_passes::float8 / s.accurate_passes_total::float8 * 100 END),
  ('passes_final_third', r.passes_into_final_third),
  ('tackles', s.tackles::float8),
  ('interceptions', s.interceptions::float8),
  ('recoveries', s.recoveries::float8),
  ('clearances', s.clearances::float8),
  ('blocks', r.shot_blocks),
  ('duels_won', r.duels_won),
  ('duel_rate', CASE WHEN r.duels_won + r.duels_lost >= 4 THEN r.duels_won / (r.duels_won + r.duels_lost) * 100 END),
  ('saves', s.saves::float8),
  ('goals_prevented', r.goals_prevented)
) v(metric, value)
WHERE v.value IS NOT NULL;
