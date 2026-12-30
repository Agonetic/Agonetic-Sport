-- vega:online
-- Matches the source answered with zeros without having followed them: 118 on 30 December 2026, 110 of them the German 3. Liga's
-- since 9 October (docs/FAILURE_MODES_MISSING_DATA.md, section 5). Their figures become blanks, the same rows as the collector
-- writes from now on (backend/vega/normalize.py, unfollowed_period and _unfollowed_players). Their clubs and players are
-- calculated again, and each match is asked for once more. Data only. Run twice, it finds nothing left.
SET LOCAL lock_timeout = '3s';

-- One reading of the whole table; the rest goes match by match.
CREATE TEMP TABLE zeros ON COMMIT DROP AS
SELECT DISTINCT season_id, match_id FROM core.team_match_stats WHERE possession_pct = 0 OR (possession_pct IS NULL AND total_shots = 0);
ANALYZE zeros;

DO $$
DECLARE
  -- What stays: the keys, the match's events and its line-ups (normalize._KEPT).
  kept CONSTANT text[] := ARRAY['season_id', 'match_id', 'team_id', 'player_id', 'period', 'updated_at', 'position_id', 'yellow_cards',
                                'red_cards', 'minutes_played', 'goals', 'assists', 'own_goals'];
  healed integer[];
  half text;
BEGIN
  -- As the collector: a match, then its rows, then what is to calculate, then the versions.
  PERFORM 1 FROM core.matches WHERE id IN (SELECT match_id FROM zeros) ORDER BY id FOR UPDATE;

  -- No possession for both teams. `whole`: no shot either, so nobody followed that period; else each figure's highest of the two.
  EXECUTE (
    SELECT format($q$
      CREATE TEMP TABLE unfollowed ON COMMIT DROP AS
      SELECT season_id, match_id, period, coalesce(max(total_shots), 0) = 0 AS whole, %s
      FROM core.team_match_stats WHERE (season_id, match_id) IN (SELECT season_id, match_id FROM zeros)
      GROUP BY season_id, match_id, period
      HAVING coalesce(max(possession_pct), 0) = 0
         AND (min(possession_pct) = 0 OR (coalesce(max(total_shots), 0) = 0 AND min(total_shots) = 0))$q$,
      string_agg(format('max(%1$I) AS %1$I', attname), ', '))
    FROM pg_attribute WHERE attrelid = 'core.team_match_stats'::regclass AND attnum > 0 AND NOT attisdropped AND attname <> ALL (kept));
  ANALYZE unfollowed;
  SELECT array_agg(DISTINCT match_id) INTO healed FROM unfollowed;
  IF healed IS NULL THEN
    RETURN;
  END IF;

  EXECUTE (
    SELECT format('UPDATE core.team_match_stats s SET updated_at = now(), %s FROM unfollowed u
                   WHERE (s.season_id, s.match_id, s.period) = (u.season_id, u.match_id, u.period)',
      string_agg(format('%1$I = CASE WHEN NOT u.whole AND u.%1$I > 0 THEN s.%1$I END', attname), ', '))
    FROM pg_attribute WHERE attrelid = 'core.team_match_stats'::regclass AND attnum > 0 AND NOT attisdropped AND attname <> ALL (kept));

  -- The players of these matches: a side that never touched the ball, in the match then in each half.
  FOREACH half IN ARRAY ARRAY['', 'half_'] LOOP
    EXECUTE (
      SELECT format($q$
        UPDATE core.player_match_%1$sstats s SET updated_at = now(), %2$s
        FROM (SELECT season_id, match_id, team_id, %3$s AS half FROM core.player_match_%1$sstats
              WHERE (season_id, match_id) IN (SELECT season_id, match_id FROM unfollowed)
              GROUP BY 1, 2, 3, 4
              HAVING coalesce(greatest(max(touches), max(accurate_passes), max(accurate_passes_total)), 0) = 0
                 AND least(min(touches), min(accurate_passes), min(accurate_passes_total)) = 0) side
        WHERE s.season_id = side.season_id AND s.match_id = side.match_id AND s.team_id IS NOT DISTINCT FROM side.team_id
          AND %3$s IS NOT DISTINCT FROM side.half$q$,
        half, string_agg(format('%I = NULL', attname), ', '), CASE half WHEN '' THEN 'NULL::core.period' ELSE 'period' END)
      FROM pg_attribute WHERE attrelid = format('core.player_match_%sstats', half)::regclass AND attnum > 0 AND NOT attisdropped
        AND attname <> ALL (kept));
  END LOOP;

  UPDATE core.matches SET revision = revision + 1, updated_at = now() WHERE id = ANY (healed);

  -- The sheets left without a figure (store.FOLLOWED) are asked for in two hours: the collector that runs while this applies is
  -- still the former one, which reads zeros as figures.
  INSERT INTO ops.missing_match_data(match_id, family, reason, requests, next_request_at)
  SELECT m.id, f.family::ops.fetch_family, 'empty', 1, now() + interval '2 hours'
  FROM core.matches m CROSS JOIN LATERAL (VALUES
    ('team_stats', EXISTS (SELECT 1 FROM core.team_match_stats s WHERE s.season_id = m.season_id AND s.match_id = m.id AND s.period = 'all'
                             AND (s.possession_pct > 0 OR s.total_shots > 0))),
    ('player_stats', EXISTS (SELECT 1 FROM core.player_match_stats s WHERE s.season_id = m.season_id AND s.match_id = m.id
                               AND (s.touches > 0 OR s.accurate_passes > 0 OR s.accurate_passes_total > 0))),
    ('player_halves', EXISTS (SELECT 1 FROM core.player_match_half_stats s WHERE s.season_id = m.season_id AND s.match_id = m.id
                                AND (s.touches > 0 OR s.accurate_passes > 0 OR s.accurate_passes_total > 0)))) f(family, followed)
  WHERE m.id = ANY (healed) AND m.status = 'finished' AND NOT f.followed
  ON CONFLICT (match_id, family) DO NOTHING;

  INSERT INTO ops.dirty_scopes(scope_kind, competition_season_id)
  SELECT 'competition_season', cs.id FROM core.competition_seasons cs
  WHERE cs.id IN (SELECT competition_season_id FROM core.matches WHERE id = ANY (healed)) AND cs.archive_key IS NULL AND cs.cup_key IS NULL
  ORDER BY cs.id
  ON CONFLICT (scope_kind, player_id, team_id, competition_season_id, cohort_id)
  DO UPDATE SET revision = ops.dirty_scopes.revision + 1, queued_at = now();

  INSERT INTO ops.resource_versions(resource_kind, resource_id)
  SELECT v.kind::ops.resource_kind, v.id FROM (
    SELECT 'home' AS kind, 1 AS id
    UNION SELECT k.kind, k.id FROM core.matches m CROSS JOIN LATERAL (
      VALUES ('match', m.id), ('competition_season', m.competition_season_id), ('team', m.home_team_id), ('team', m.away_team_id)) k(kind, id)
      WHERE m.id = ANY (healed)
    UNION SELECT 'player', p.player_id FROM core.player_match_stats p WHERE (p.season_id, p.match_id) IN (SELECT season_id, match_id FROM unfollowed)
  ) v ORDER BY v.kind COLLATE "C", v.id
  ON CONFLICT (resource_kind, resource_id) DO UPDATE SET version = ops.resource_versions.version + 1, updated_at = now();
END $$;
