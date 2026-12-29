-- vega:online
-- A disputed Transfermarkt link may still name the previous player after a
-- merge. Use the same current-key and direct-owner checks as contracts (139)
-- for each market-value reader, without changing historical observations.
SET LOCAL lock_timeout = '3s';

CREATE VIEW core.undisputed_market_values AS
SELECT v.player_id, v.valued_at, v.value_eur, v.team_id, v.provider_club, v.absent_since, v.as_of
FROM core.player_market_values v
WHERE v.source = 'transfermarkt' AND v.value_eur >= 0
  AND NOT EXISTS (
    SELECT 1 FROM ops.provider_links d
    WHERE d.entity_type = 'player' AND d.provider = 'transfermarkt'
      AND d.entity_id = v.player_id AND d.quarantined_at IS NOT NULL)
  AND NOT EXISTS (
    SELECT 1 FROM ops.provider_links d
    JOIN core.provider_ids i ON i.entity_type = d.entity_type AND i.provider = d.provider
      AND i.provider_key = d.provider_key AND i.is_current
    WHERE d.entity_type = 'player' AND d.provider = 'transfermarkt'
      AND d.quarantined_at IS NOT NULL AND i.entity_id = v.player_id);

CREATE OR REPLACE VIEW api.player_market_values AS
SELECT v.player_id, v.valued_at, v.value_eur::float8 AS value_eur,
  api.public_id('team', v.team_id) AS club_id, coalesce(t.name, c.name) AS club_name, a.source_url AS club_image_url,
  v.absent_since
FROM core.undisputed_market_values v
LEFT JOIN core.teams t ON t.id = v.team_id
LEFT JOIN core.assets a ON a.id = t.crest_asset_id
LEFT JOIN core.provider_clubs c ON c.provider = 'transfermarkt' AND c.provider_key = v.provider_club;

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
  SELECT pp.birth_date FROM core.provider_ids i
  JOIN core.provider_players pp ON pp.provider = i.provider AND pp.provider_key = i.provider_key
  WHERE p.birth_date IS NULL AND i.entity_type = 'player' AND i.provider = 'transfermarkt' AND i.entity_id = p.id AND i.is_current
    AND pp.birth_date IS NOT NULL
    AND NOT EXISTS (SELECT 1 FROM ops.provider_links l WHERE l.entity_type = 'player' AND l.provider = 'transfermarkt'
                    AND l.provider_key = i.provider_key AND l.quarantined_at IS NOT NULL)
  LIMIT 1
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

CREATE OR REPLACE VIEW api.player_replacement_values AS
SELECT s.id AS season_id, v.player_id AS player_key, v.value_eur::float8 AS value_eur
FROM core.seasons s
CROSS JOIN LATERAL (
  SELECT DISTINCT ON (mv.player_id) mv.player_id, mv.value_eur
  FROM core.undisputed_market_values mv
  WHERE mv.value_eur > 0 AND mv.absent_since IS NULL
    AND mv.valued_at <= least(current_date, CASE
      WHEN s.label ~ '^\d{4}/\d{4}$' THEN make_date(split_part(s.label, '/', 2)::int, 6, 30)
      WHEN s.label ~ '^\d{4}$' THEN make_date(s.label::int, 12, 31)
    END)
  ORDER BY mv.player_id, mv.valued_at DESC
) v;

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
      SELECT pr.birth_date
      FROM core.provider_ids pi
      JOIN core.provider_players pr ON pr.provider = pi.provider AND pr.provider_key = pi.provider_key
      WHERE pi.entity_type = 'player' AND pi.provider = 'transfermarkt' AND pi.entity_id = hp.player_id AND pi.is_current
        AND NOT EXISTS (SELECT 1 FROM ops.provider_links q WHERE q.entity_type = 'player' AND q.provider = 'transfermarkt'
                        AND q.provider_key = pi.provider_key AND q.quarantined_at IS NOT NULL)
      ORDER BY pr.read_on DESC LIMIT 1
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
      FROM core.provider_ids i
      JOIN core.provider_clubs p ON p.provider = i.provider AND p.provider_key = i.provider_key
      WHERE (SELECT current_flag FROM is_live)
        AND i.entity_type = 'team' AND i.provider = 'transfermarkt' AND i.entity_id = c.team_id AND i.is_current
        AND NOT EXISTS (SELECT 1 FROM ops.provider_links q WHERE q.entity_type = 'team' AND q.provider = 'transfermarkt'
                        AND q.provider_key = i.provider_key AND q.quarantined_at IS NOT NULL)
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
