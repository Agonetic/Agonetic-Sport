-- vega:online
SET LOCAL lock_timeout = '3s';

-- A reader stops on a disputed owner, including a dispute under a retired key,
-- or a disputed current key, including a dispute recorded against a former owner.
-- This is deliberately narrower than ops.identity_guard_blocks, which also
-- freezes unreviewed candidates against future writes.
CREATE VIEW core.disputed_transfermarkt_entities AS
WITH disputes AS NOT MATERIALIZED (
  SELECT entity_type, provider_key, entity_id
  FROM ops.provider_links
  WHERE provider = 'transfermarkt' AND quarantined_at IS NOT NULL
  UNION ALL
  SELECT entity_type, target_key, entity_id
  FROM ops.reep_links
  WHERE target_provider = 'transfermarkt' AND status = 'quarantined'
)
SELECT d.entity_type, d.entity_id FROM disputes d
UNION ALL
SELECT i.entity_type, i.entity_id FROM disputes d
JOIN core.provider_ids i ON i.entity_type = d.entity_type AND i.provider = 'transfermarkt'
  AND i.provider_key = d.provider_key AND i.is_current;

CREATE VIEW core.undisputed_transfermarkt_ids AS
SELECT i.entity_type, i.entity_id, i.provider_key
FROM core.provider_ids i
WHERE i.provider = 'transfermarkt' AND i.is_current
  AND NOT EXISTS (SELECT FROM core.disputed_transfermarkt_entities d
                  WHERE d.entity_type = i.entity_type AND d.entity_id = i.entity_id);

-- 008 permits one current key per player. Each age read uses this date only
-- when the player's independently recorded birth date is missing.
CREATE VIEW core.linked_transfermarkt_births AS
SELECT i.entity_id AS player_id, p.birth_date
FROM core.undisputed_transfermarkt_ids i
JOIN core.provider_players p ON p.provider = 'transfermarkt' AND p.provider_key = i.provider_key
WHERE i.entity_type = 'player' AND p.birth_date IS NOT NULL;

-- read_at belongs to the last accepted list, even after a later refresh failed.
CREATE VIEW core.transfermarkt_player_receipts AS
SELECT i.entity_id AS player_key, r.kind, r.read_at
FROM core.undisputed_transfermarkt_ids i
JOIN ops.transfermarkt_reads r ON r.provider_key = i.provider_key AND r.read_at IS NOT NULL
WHERE i.entity_type = 'player';

REVOKE ALL ON core.disputed_transfermarkt_entities, core.undisputed_transfermarkt_ids,
  core.linked_transfermarkt_births, core.transfermarkt_player_receipts FROM PUBLIC, vega_collect, vega_calc, vega_read;

CREATE OR REPLACE VIEW api.player_transfer_reads AS
SELECT player_key, read_at FROM core.transfermarkt_player_receipts WHERE kind = 'transfers';

CREATE OR REPLACE VIEW api.player_transfers AS
SELECT x.player_id AS player_key, x.transfer_date, x.kind::text AS kind, x.fee_eur::float8 AS fee_eur, x.source_key,
  api.public_id('team', x.from_team_id) AS from_id, coalesce(ft.name, fc.name) AS from_name, fa.source_url AS from_image_url,
  api.public_id('team', x.to_team_id) AS to_id, coalesce(tt.name, tc.name) AS to_name, ta.source_url AS to_image_url,
  x.absent_since
FROM core.player_transfers x
LEFT JOIN core.teams ft ON ft.id = x.from_team_id
LEFT JOIN core.assets fa ON fa.id = ft.crest_asset_id
LEFT JOIN core.provider_clubs fc ON fc.provider = 'transfermarkt' AND fc.provider_key = x.from_provider_club
LEFT JOIN core.teams tt ON tt.id = x.to_team_id
LEFT JOIN core.assets ta ON ta.id = tt.crest_asset_id
LEFT JOIN core.provider_clubs tc ON tc.provider = 'transfermarkt' AND tc.provider_key = x.to_provider_club
WHERE x.source = 'transfermarkt' AND NOT x.pending AND x.transfer_date IS NOT NULL
  AND NOT EXISTS (SELECT FROM core.disputed_transfermarkt_entities d
                  WHERE d.entity_type = 'player' AND d.entity_id = x.player_id);

CREATE OR REPLACE VIEW api.player_injury_reads AS
SELECT player_key, read_at FROM core.transfermarkt_player_receipts WHERE kind = 'injuries';

CREATE OR REPLACE VIEW api.player_injuries AS
SELECT i.player_id AS player_key, api.public_id('player', i.player_id) AS player_id, i.kind::text AS kind, i.label,
  i.start_date, i.end_date, i.days, i.matches_missed, i.season_year, i.absent_since
FROM core.player_injuries i
WHERE i.source = 'transfermarkt'
  AND NOT EXISTS (SELECT FROM core.disputed_transfermarkt_entities d
                  WHERE d.entity_type = 'player' AND d.entity_id = i.player_id);

CREATE OR REPLACE VIEW api.player_suspension_reads AS
SELECT player_key, read_at FROM core.transfermarkt_player_receipts WHERE kind = 'suspensions';

CREATE OR REPLACE VIEW api.player_suspensions AS
SELECT s.player_id AS player_key, api.public_id('player', s.player_id) AS player_id, 'suspension'::text AS kind, s.label,
  s.start_date, s.end_date, s.days, s.matches_missed, s.matches_possible, s.competition_code,
  CASE WHEN s.competition_id IS NOT NULL THEN api.public_id('competition', s.competition_id) END AS competition_id,
  c.name AS competition_name, s.season_year, s.absent_since
FROM core.player_suspensions s
LEFT JOIN core.competitions c ON c.id = s.competition_id
WHERE s.source = 'transfermarkt'
  AND NOT EXISTS (SELECT FROM core.disputed_transfermarkt_entities d
                  WHERE d.entity_type = 'player' AND d.entity_id = s.player_id);

CREATE OR REPLACE VIEW core.undisputed_market_values AS
SELECT v.player_id, v.valued_at, v.value_eur, v.team_id, v.provider_club, v.absent_since, v.as_of
FROM core.player_market_values v
WHERE v.source = 'transfermarkt' AND v.value_eur >= 0
  AND NOT EXISTS (SELECT FROM core.disputed_transfermarkt_entities d
                  WHERE d.entity_type = 'player' AND d.entity_id = v.player_id);

CREATE OR REPLACE VIEW api.confirmed_player_contracts AS
SELECT c.player_id, min(c.team_id) AS team_id, min(c.end_date) AS end_date,
  min(c.end_season_year) AS end_season_year, min(c.end_season_competition) AS end_season_competition
FROM core.player_contracts c
WHERE c.as_of <= current_date AND c.start_date <= current_date
  AND CASE WHEN c.end_date IS NOT NULL THEN c.end_date >= current_date
           WHEN c.end_season_year IS NOT NULL THEN c.end_season_year >= extract(year FROM current_date)
           ELSE true END
  AND (c.superseded_on IS NULL OR c.superseded_on > current_date)
  AND NOT (c.source = 'transfermarkt' AND EXISTS (
    SELECT FROM core.disputed_transfermarkt_entities d
    WHERE d.entity_type = 'player' AND d.entity_id = c.player_id))
GROUP BY c.player_id
HAVING count(DISTINCT c.team_id) = 1
  AND count(DISTINCT (c.end_date, c.end_season_year, c.end_season_competition)) = 1
  AND bool_and(c.end_date IS NOT NULL OR c.end_season_year IS NOT NULL);

CREATE OR REPLACE VIEW api.player_profiles AS
SELECT p.id AS player_id, api.public_id('player', p.id) AS public_id, p.name, p.short_name, p.position_id, p.country_code,
  p.shirt_number, ph.source_url AS image_url, coalesce(p.birth_date, linked.birth_date)::text AS birth_date, p.height_cm,
  p.preferred_foot::text AS preferred_foot, contract.end_date::text AS contract_until,
  t.name AS contract_team,
  coalesce(live.contract_until, observed.contract_until)::text AS observed_contract_until,
  CASE WHEN live.contract_until IS NOT NULL THEN coalesce(live_team.name, live_club.name) ELSE observed.club_name END AS observed_contract_team,
  CASE WHEN live.contract_until IS NOT NULL THEN live.read_on ELSE observed.observed_on END::text AS observed_contract_on,
  contract.end_season_year AS contract_until_season,
  contract.end_season_competition AS contract_season_competition,
  market.value_eur AS market_value_eur, market.valued_at::text AS market_value_updated_at
FROM core.players p
LEFT JOIN core.assets ph ON ph.id = p.photo_asset_id
LEFT JOIN api.confirmed_player_contracts contract ON contract.player_id = p.id
LEFT JOIN core.teams t ON t.id = contract.team_id
LEFT JOIN LATERAL (
  SELECT true AS doubted FROM core.disputed_transfermarkt_entities d
  WHERE d.entity_type = 'player' AND d.entity_id = p.id
  LIMIT 1
) doubt ON true
LEFT JOIN core.player_fact_observations observed
  ON observed.player_id = p.id AND observed.source = 'transfermarkt_snapshot' AND doubt.doubted IS NULL
  AND observed.contract_until IS NOT NULL AND observed.club_name IS NOT NULL
  AND (observed.birth_date IS NULL OR observed.birth_date = p.birth_date)
LEFT JOIN core.provider_ids link ON link.entity_type = 'player' AND link.provider = 'transfermarkt'
  AND link.entity_id = p.id AND link.is_current AND doubt.doubted IS NULL
LEFT JOIN core.provider_players linked ON linked.provider = 'transfermarkt' AND linked.provider_key = link.provider_key
LEFT JOIN core.provider_players live ON live.provider = 'transfermarkt' AND live.provider_key = link.provider_key
  AND live.contract_until >= current_date
LEFT JOIN core.undisputed_transfermarkt_ids club_link ON club_link.entity_type = 'team'
  AND club_link.provider_key = live.provider_club
LEFT JOIN core.teams live_team ON live_team.id = club_link.entity_id
LEFT JOIN core.provider_clubs live_club ON live_club.provider = 'transfermarkt' AND live_club.provider_key = live.provider_club
LEFT JOIN LATERAL (
  SELECT v.value_eur, v.valued_at FROM api.player_market_values v
  WHERE v.player_id = p.id ORDER BY v.valued_at DESC LIMIT 1
) market ON true
WHERE p.merged_into IS NULL;

CREATE OR REPLACE VIEW api.player_replacement_ages AS
SELECT e.season_id, e.player_id AS player_key,
  core.age_on(
    coalesce(p.birth_date, l.birth_date),
    least(current_date, CASE
      WHEN s.label ~ '^\d{4}/\d{4}$' THEN make_date(split_part(s.label, '/', 2)::int, 6, 30)
      WHEN s.label ~ '^\d{4}$' THEN make_date(s.label::int, 12, 31)
    END)
  ) AS age
FROM agg.player_embeddings e
JOIN core.seasons s ON s.id = e.season_id
JOIN core.players p ON p.id = e.player_id
LEFT JOIN core.linked_transfermarkt_births l ON l.player_id = e.player_id AND p.birth_date IS NULL;

CREATE OR REPLACE VIEW api.player_replacement_facts AS
SELECT e.season_id, e.player_id AS player_key,
  core.age_on(coalesce(p.birth_date, linked.birth_date), d.as_of) AS age,
  v.value_eur::float8 AS value_eur, v.valued_at::text AS value_date,
  CASE WHEN g.matches >= 5 AND g.minutes > 0 THEN (100 / (1 + power(10, -(g.zm / g.minutes) / 4.0)))::float8 END AS grade
FROM agg.player_embeddings e
JOIN core.seasons s ON s.id = e.season_id
CROSS JOIN LATERAL (
  SELECT least(current_date, CASE WHEN s.label ~ '^\d{4}/\d{4}$' THEN make_date(split_part(s.label, '/', 2)::int, 6, 30)
                                  WHEN s.label ~ '^\d{4}$' THEN make_date(s.label::int, 12, 31) END) AS as_of
) d
JOIN core.players p ON p.id = e.player_id
LEFT JOIN LATERAL (
  SELECT b.birth_date FROM core.linked_transfermarkt_births b
  WHERE p.birth_date IS NULL AND b.player_id = p.id LIMIT 1
) linked ON true
LEFT JOIN LATERAL (
  SELECT mv.value_eur, mv.valued_at FROM core.undisputed_market_values mv
  WHERE mv.player_id = e.player_id AND mv.value_eur > 0 AND mv.absent_since IS NULL
    AND mv.valued_at <= d.as_of
  ORDER BY mv.valued_at DESC LIMIT 1
) v ON true
LEFT JOIN LATERAL (
  SELECT sum(x.grade_count) AS matches, sum(x.grade_minutes)::float8 AS minutes, sum(x.zm_sum) AS zm
  FROM agg.player_grade_editions x WHERE x.season_id = e.season_id AND x.player_id = e.player_id
) g ON true;

CREATE OR REPLACE FUNCTION api.club_age_minutes(season_key smallint, club_key integer)
RETURNS TABLE(age integer, minutes integer)
LANGUAGE sql STABLE STRICT SECURITY DEFINER SET search_path = pg_catalog AS $$
  WITH matches AS MATERIALIZED (
    SELECT m.id, m.match_date
    FROM core.matches m
    WHERE m.season_id = season_key AND m.status = 'finished'
      AND (m.home_team_id = club_key OR m.away_team_id = club_key)
  ), played AS MATERIALIZED (
    SELECT s.match_id, s.player_id, s.minutes_played
    FROM core.player_match_stats s
    WHERE s.season_id = season_key AND s.team_id = club_key AND s.minutes_played > 0
      AND s.match_id = ANY(ARRAY(SELECT id FROM matches))
  ), births AS MATERIALIZED (
    SELECT p.id AS player_id, coalesce(p.birth_date, (
      SELECT b.birth_date FROM core.linked_transfermarkt_births b WHERE b.player_id = p.id
    )) AS birth_date
    FROM core.players p
    WHERE p.id = ANY(ARRAY(SELECT DISTINCT player_id FROM played))
  )
  SELECT core.age_on(b.birth_date, m.match_date) AS age, sum(s.minutes_played)::int AS minutes
  FROM played s
  JOIN matches m ON m.id = s.match_id
  JOIN births b ON b.player_id = s.player_id
  GROUP BY 1
$$;
REVOKE ALL ON FUNCTION api.club_age_minutes(smallint, integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION api.club_age_minutes(smallint, integer) TO vega_read;

CREATE OR REPLACE FUNCTION api.club_squad(season_key smallint, club_key integer)
RETURNS TABLE(squad_value_eur bigint, top18_value_eur bigint, average_age float8, squad_size integer, read_on date,
  league_rank integer, league_clubs integer, league_valued integer)
LANGUAGE sql STABLE STRICT SECURITY DEFINER SET search_path = pg_catalog AS $$
  WITH league AS MATERIALIZED (
    SELECT m.competition_season_id AS id
    FROM core.matches m
    JOIN core.competition_seasons cs ON cs.id = m.competition_season_id AND cs.archive_key IS NULL AND cs.cup_key IS NULL
    JOIN agg.league_levels l ON l.competition_id = cs.competition_id
    WHERE m.season_id = season_key AND (m.home_team_id = club_key OR m.away_team_id = club_key)
    GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 1
  ), clubs AS MATERIALIZED (
    SELECT t.id AS team_id
    FROM core.matches m CROSS JOIN LATERAL (VALUES (m.home_team_id), (m.away_team_id)) t(id)
    WHERE m.season_id = season_key AND m.competition_season_id = (SELECT id FROM league) AND t.id IS NOT NULL
    UNION SELECT club_key
  ), is_live AS MATERIALIZED (
    SELECT NOT EXISTS (
        -- For each later edition, one entry of matches_finished_season_edition_kickoff, whose whole condition is said here: without it an
        -- edition created early is read match after match, none played.
        SELECT FROM core.competition_seasons e
        JOIN agg.league_levels l ON l.competition_id = e.competition_id
        CROSS JOIN LATERAL (
          SELECT FROM core.matches m
          WHERE m.season_id = e.season_id AND m.competition_season_id = e.id
            AND m.status = 'finished' AND m.home_score >= 0 AND m.away_score >= 0
            AND m.match_date >= make_date(e.season_id, 7, 1) LIMIT 1
        ) result
        WHERE e.season_id > season_key AND e.archive_key IS NULL AND e.cup_key IS NULL AND e.native_label ~ '^[0-9]{4}[/-][0-9]{4}$')
      AND NOT EXISTS (
        SELECT FROM core.matches m
        JOIN core.competition_seasons e ON e.id = m.competition_season_id AND e.archive_key IS NULL AND e.cup_key IS NULL
        JOIN agg.league_levels l ON l.competition_id = e.competition_id
        JOIN core.match_coverage c ON c.season_id = m.season_id AND c.match_id = m.id AND c.player_stats = 'ok'
        WHERE m.season_id > season_key AND m.status = 'finished' AND (m.home_team_id = club_key OR m.away_team_id = club_key)) AS current_flag
  ), historical_matches AS MATERIALIZED (
    -- The finished matches of the league's clubs, in every competition: no index of the statistics begins with the club.
    SELECT m.id FROM clubs c JOIN core.matches m ON m.season_id = season_key AND m.home_team_id = c.team_id AND m.status = 'finished'
    WHERE NOT (SELECT current_flag FROM is_live)
    UNION
    SELECT m.id FROM clubs c JOIN core.matches m ON m.season_id = season_key AND m.away_team_id = c.team_id AND m.status = 'finished'
    WHERE NOT (SELECT current_flag FROM is_live)
  ), fielded AS MATERIALIZED (
    SELECT DISTINCT s.team_id, s.player_id
    FROM historical_matches h
    CROSS JOIN LATERAL (
      SELECT x.team_id, x.player_id FROM core.player_match_stats x
      WHERE x.season_id = season_key AND x.match_id = h.id AND x.minutes_played > 0 OFFSET 0) s
    JOIN clubs c ON c.team_id = s.team_id
  ), elsewhere AS MATERIALIZED (
    -- A player the source gives to a club in a match of two others: the season's list of who played for whom, worked out
    -- from the same rows whatever the match, names him; his own rows then say it.
    SELECT r.team_id, r.player_id
    FROM agg.player_list_teams r JOIN clubs c ON c.team_id = r.team_id
    WHERE r.season_id = season_key AND NOT (SELECT current_flag FROM is_live)
    EXCEPT
    SELECT f.team_id, f.player_id FROM fielded f
  ), historical_players AS MATERIALIZED (
    SELECT f.team_id, f.player_id FROM fielded f
    UNION ALL
    SELECT e.team_id, e.player_id
    FROM elsewhere e
    CROSS JOIN LATERAL (
      -- LIMIT: his rows alone, by the index. As a condition, the season's appearances were hashed for a few players.
      SELECT 1 FROM core.player_match_stats x
      JOIN core.matches m ON m.season_id = season_key AND m.id = x.match_id AND m.status = 'finished'
      WHERE x.season_id = season_key AND x.player_id = e.player_id AND x.team_id = e.team_id AND x.minutes_played > 0 LIMIT 1) said
  ), historical_values AS MATERIALIZED (
    SELECT hp.team_id, hp.player_id, mv.value_eur, mv.valued_at,
      coalesce(p.birth_date, pp.birth_date) AS birth_date,
      row_number() OVER (PARTITION BY hp.team_id ORDER BY mv.value_eur DESC NULLS LAST, hp.player_id) AS val_rank
    FROM historical_players hp
    JOIN core.players p ON p.id = hp.player_id
    LEFT JOIN LATERAL (
      SELECT x.value_eur, x.valued_at
      FROM core.undisputed_market_values x
      WHERE x.player_id = hp.player_id
        AND x.valued_at <= make_date(season_key::integer + 1, 6, 30)
      ORDER BY x.valued_at DESC, x.as_of DESC LIMIT 1
    ) mv ON true
    LEFT JOIN LATERAL (
      SELECT b.birth_date FROM core.linked_transfermarkt_births b
      WHERE b.player_id = hp.player_id LIMIT 1
    ) pp ON p.birth_date IS NULL
  ), historical_clubs AS MATERIALIZED (
    SELECT hv.team_id,
      sum(hv.value_eur)::bigint AS squad_value_eur,
      sum(hv.value_eur) FILTER (WHERE hv.val_rank <= 18)::bigint AS top18_value_eur,
      avg(core.age_on(hv.birth_date, make_date(season_key::integer + 1, 1, 1)))::numeric(4,1) AS average_age,
      count(*)::integer AS squad_size,
      max(hv.valued_at)::date AS read_on
    FROM historical_values hv
    GROUP BY hv.team_id
    HAVING sum(hv.value_eur) > 0
  ), valued AS MATERIALIZED (
    SELECT c.team_id, r.squad_value_eur, r.top18_value_eur, r.average_age::float8 AS average_age, r.squad_size::integer AS squad_size, r.read_on
    FROM clubs c
    LEFT JOIN LATERAL (
      SELECT p.squad_value_eur, p.top18_value_eur, p.average_age, p.squad_size, p.read_on
      FROM core.undisputed_transfermarkt_ids i
      JOIN core.provider_clubs p ON p.provider = 'transfermarkt' AND p.provider_key = i.provider_key
      WHERE (SELECT current_flag FROM is_live)
        AND i.entity_type = 'team' AND i.entity_id = c.team_id
      ORDER BY p.read_on DESC LIMIT 1
    ) r ON (SELECT current_flag FROM is_live)
    WHERE (SELECT current_flag FROM is_live)
    UNION ALL
    SELECT c.team_id, hc.squad_value_eur, hc.top18_value_eur, hc.average_age::float8, hc.squad_size, hc.read_on
    FROM clubs c
    LEFT JOIN historical_clubs hc ON hc.team_id = c.team_id
    WHERE NOT (SELECT current_flag FROM is_live)
  )
  SELECT v.squad_value_eur, v.top18_value_eur, v.average_age, v.squad_size, v.read_on,
    CASE WHEN EXISTS (SELECT 1 FROM league) THEN (SELECT count(*)::integer + 1 FROM valued o WHERE o.squad_value_eur > v.squad_value_eur) END,
    CASE WHEN EXISTS (SELECT 1 FROM league) THEN (SELECT count(*)::integer FROM valued) END,
    CASE WHEN EXISTS (SELECT 1 FROM league) THEN (SELECT count(o.squad_value_eur)::integer FROM valued o) END
  FROM valued v
  WHERE v.team_id = club_key AND v.squad_value_eur IS NOT NULL
$$;
REVOKE ALL ON FUNCTION api.club_squad(smallint, integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION api.club_squad(smallint, integer) TO vega_read;

CREATE OR REPLACE VIEW api.team_absence_players AS
WITH settings AS (SELECT 45 AS fresh_days),
clubs AS (
  SELECT i.entity_id AS team_key, i.provider_key AS club_key,
    (SELECT max(q.season_year) FROM core.provider_squads q
     WHERE q.provider = 'transfermarkt' AND q.club_key = i.provider_key AND q.absent_since IS NULL) AS season_year
  FROM core.undisputed_transfermarkt_ids i
  WHERE i.entity_type = 'team'
),
members AS (
  SELECT c.team_key, false AS is_national, q.player_key AS provider_key, m.player_key
  FROM clubs c
  JOIN core.provider_squads q ON q.provider = 'transfermarkt' AND q.club_key = c.club_key AND q.season_year = c.season_year
    AND q.absent_since IS NULL
  LEFT JOIN LATERAL (
    SELECT i.entity_id AS player_key FROM core.undisputed_transfermarkt_ids i
    WHERE i.entity_type = 'player' AND i.provider_key = q.player_key
  ) m ON true
  UNION ALL
  SELECT t.id, true, k.provider_key, CASE WHEN k.provider_key IS NOT NULL THEN n.player_key END
  FROM core.teams t
  CROSS JOIN LATERAL (SELECT DISTINCT api.internal_id('player', api.public_id('player', np.player_key)) AS player_key
                      FROM api.nation_squad(t.id) np) n
  LEFT JOIN LATERAL (
    SELECT i.provider_key FROM core.undisputed_transfermarkt_ids i
    WHERE i.entity_type = 'player' AND i.entity_id = n.player_key
    LIMIT 1
  ) k ON true
  WHERE t.is_national IS TRUE
    AND NOT EXISTS (SELECT 1 FROM core.provider_ids i WHERE i.entity_type = 'team' AND i.provider = 'transfermarkt'
                    AND i.entity_id = t.id AND i.is_current)
)
SELECT q.team_key, q.is_national, q.provider_key, q.player_key, api.public_id('player', q.player_key) AS player_id, p.name,
  ph.source_url AS image_url, w.role, ri.read_at AS injuries_read_at, rs.read_at AS suspensions_read_at,
  (ri.read_at >= current_date - st.fresh_days AND rs.read_at >= current_date - st.fresh_days) IS TRUE AS is_read,
  CASE WHEN (ri.read_at >= current_date - st.fresh_days AND rs.read_at >= current_date - st.fresh_days) IS TRUE
       THEN least(ri.read_at, rs.read_at)::date END AS read_on
FROM members q
CROSS JOIN settings st
LEFT JOIN core.players p ON p.id = q.player_key
LEFT JOIN core.assets ph ON ph.id = p.photo_asset_id
LEFT JOIN LATERAL (
  SELECT w.position AS role
  FROM agg.player_level w
  WHERE w.player_id = q.player_key
  ORDER BY w.season_id DESC
  LIMIT 1
) w ON true
LEFT JOIN ops.transfermarkt_reads ri ON q.player_key IS NOT NULL AND ri.kind = 'injuries' AND ri.provider_key = q.provider_key
  AND ri.read_at IS NOT NULL
LEFT JOIN ops.transfermarkt_reads rs ON q.player_key IS NOT NULL AND rs.kind = 'suspensions' AND rs.provider_key = q.provider_key
  AND rs.read_at IS NOT NULL;

CREATE OR REPLACE VIEW api.match_absence_players AS
WITH settings AS (SELECT 45 AS fresh_days)
SELECT m.id AS match_key, m.day, s.side, s.team_key, q.is_national, q.provider_key, q.player_key,
  api.public_id('player', q.player_key) AS player_id, p.name, ph.source_url AS image_url, w.role,
  ri.read_at AS injuries_read_at, rs.read_at AS suspensions_read_at,
  (q.player_key IS NOT NULL AND ri.read_at::date >= m.day - st.fresh_days) IS TRUE AS is_read
FROM (SELECT mm.id, mm.season_id, coalesce(mm.match_date, (mm.kickoff_at AT TIME ZONE 'UTC')::date) AS day, mm.home_team_id,
        mm.away_team_id
      FROM core.matches mm) m
CROSS JOIN settings st
CROSS JOIN LATERAL (VALUES ('home'::text, m.home_team_id), ('away'::text, m.away_team_id)) s(side, team_key)
CROSS JOIN LATERAL (
  SELECT false AS is_national, q.player_key AS provider_key, l.player_key
  FROM core.undisputed_transfermarkt_ids i
  CROSS JOIN LATERAL (
    SELECT max(y.season_year) AS season_year FROM core.provider_squads y
    WHERE y.provider = 'transfermarkt' AND y.club_key = i.provider_key AND y.season_year IN (m.season_id, m.season_id - 1)
      AND (y.absent_since IS NULL OR y.absent_since > m.day)
  ) c
  JOIN core.provider_squads q ON q.provider = 'transfermarkt' AND q.club_key = i.provider_key AND q.season_year = c.season_year
    AND (q.absent_since IS NULL OR q.absent_since > m.day)
  LEFT JOIN LATERAL (
    SELECT j.entity_id AS player_key FROM core.undisputed_transfermarkt_ids j
    WHERE j.entity_type = 'player' AND j.provider_key = q.player_key
  ) l ON true
  WHERE i.entity_type = 'team' AND i.entity_id = s.team_key
    AND NOT EXISTS (
      SELECT 1 FROM (SELECT x.to_team_id FROM core.player_transfers x
                     WHERE x.player_id = l.player_key AND x.source = 'transfermarkt' AND NOT x.pending AND x.absent_since IS NULL
                       AND x.transfer_date <= m.day
                     -- Reverse the transfer history's numeric provider order. Old unkeyed moves keep their id tie-breaker.
                     ORDER BY x.transfer_date DESC, length(x.source_key) DESC, x.source_key DESC, x.id DESC LIMIT 1) last
      WHERE last.to_team_id IS NOT NULL AND last.to_team_id <> s.team_key)
    AND NOT (
      EXISTS (SELECT 1 FROM core.player_transfers x
              WHERE x.player_id = l.player_key AND x.source = 'transfermarkt' AND NOT x.pending AND x.absent_since IS NULL
                AND x.to_team_id = s.team_key AND x.transfer_date > m.day)
      AND NOT EXISTS (SELECT 1 FROM core.player_transfers x
                      WHERE x.player_id = l.player_key AND x.source = 'transfermarkt' AND NOT x.pending AND x.absent_since IS NULL
                        AND x.to_team_id = s.team_key AND x.transfer_date <= m.day))
  UNION ALL
  SELECT true, k.provider_key, CASE WHEN k.provider_key IS NOT NULL THEN n.player_key END
  FROM core.teams t
  CROSS JOIN LATERAL (SELECT DISTINCT api.internal_id('player', api.public_id('player', np.player_key)) AS player_key
                      FROM api.nation_squad(t.id) np) n
  LEFT JOIN LATERAL (
    SELECT j.provider_key FROM core.undisputed_transfermarkt_ids j
    WHERE j.entity_type = 'player' AND j.entity_id = n.player_key
    LIMIT 1
  ) k ON true
  WHERE t.id = s.team_key AND t.is_national IS TRUE
    AND NOT EXISTS (SELECT 1 FROM core.provider_ids j WHERE j.entity_type = 'team' AND j.provider = 'transfermarkt'
                    AND j.entity_id = t.id AND j.is_current)
) q
LEFT JOIN core.players p ON p.id = q.player_key
LEFT JOIN core.assets ph ON ph.id = p.photo_asset_id
LEFT JOIN LATERAL (
  SELECT w.position AS role
  FROM agg.player_level w
  WHERE w.player_id = q.player_key
  ORDER BY w.season_id DESC
  LIMIT 1
) w ON true
LEFT JOIN ops.transfermarkt_reads ri ON q.player_key IS NOT NULL AND ri.kind = 'injuries' AND ri.provider_key = q.provider_key
  AND ri.read_at IS NOT NULL
LEFT JOIN ops.transfermarkt_reads rs ON q.player_key IS NOT NULL AND rs.kind = 'suspensions' AND rs.provider_key = q.provider_key
  AND rs.read_at IS NOT NULL;
