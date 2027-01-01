-- vega:online
SET LOCAL lock_timeout = '3s';

-- 008 permits one current key per (type, owner, provider). For a current link
-- a dispute therefore reaches it by owner or by this exact key. Probe each
-- ledger directly instead of rebuilding the set of disputes for every player.
-- Keep the set-based plan for full player lists and replacement searches.
-- The HTTP test compares these links with core.undisputed_transfermarkt_ids in both directions.
CREATE OR REPLACE VIEW core.absence_squad_links AS
SELECT i.entity_type, i.entity_id, i.provider_key
FROM core.provider_ids i
WHERE i.provider = 'transfermarkt' AND i.is_current
  AND NOT EXISTS (SELECT FROM ops.provider_links d
                  WHERE d.provider = 'transfermarkt' AND d.quarantined_at IS NOT NULL
                    AND d.entity_type = i.entity_type AND d.entity_id = i.entity_id)
  AND NOT EXISTS (SELECT FROM ops.provider_links d
                  WHERE d.provider = 'transfermarkt' AND d.quarantined_at IS NOT NULL
                    AND d.entity_type = i.entity_type AND d.provider_key = i.provider_key)
  AND NOT EXISTS (SELECT FROM ops.reep_links d
                  WHERE d.target_provider = 'transfermarkt' AND d.status = 'quarantined'
                    AND d.entity_type = i.entity_type AND d.entity_id = i.entity_id)
  AND NOT EXISTS (SELECT FROM ops.reep_links d
                  WHERE d.target_provider = 'transfermarkt' AND d.status = 'quarantined'
                    AND d.entity_type = i.entity_type AND d.target_key = i.provider_key);

REVOKE ALL ON core.absence_squad_links FROM PUBLIC, vega_collect, vega_calc, vega_read;

-- Keep each squad member's lookup correlated to its key, as for nations.
-- The primary key of provider_ids makes both LIMITs lossless.
CREATE OR REPLACE VIEW api.team_absence_players AS
WITH settings AS (SELECT 45 AS fresh_days),
clubs AS (
  SELECT i.entity_id AS team_key, i.provider_key AS club_key,
    (SELECT max(q.season_year) FROM core.provider_squads q
     WHERE q.provider = 'transfermarkt' AND q.club_key = i.provider_key AND q.absent_since IS NULL) AS season_year
  FROM core.absence_squad_links i
  WHERE i.entity_type = 'team'
),
members AS (
  SELECT c.team_key, false AS is_national, q.player_key AS provider_key, m.player_key
  FROM clubs c
  JOIN core.provider_squads q ON q.provider = 'transfermarkt' AND q.club_key = c.club_key AND q.season_year = c.season_year
    AND q.absent_since IS NULL
  LEFT JOIN LATERAL (
    SELECT i.entity_id AS player_key FROM core.absence_squad_links i
    WHERE i.entity_type = 'player' AND i.provider_key = q.player_key
    LIMIT 1
  ) m ON true
  UNION ALL
  SELECT t.id, true, k.provider_key, CASE WHEN k.provider_key IS NOT NULL THEN n.player_key END
  FROM core.teams t
  CROSS JOIN LATERAL (SELECT DISTINCT api.internal_id('player', api.public_id('player', np.player_key)) AS player_key
                      FROM api.nation_squad(t.id) np) n
  LEFT JOIN LATERAL (
    SELECT i.provider_key FROM core.absence_squad_links i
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
  FROM core.absence_squad_links i
  CROSS JOIN LATERAL (
    SELECT max(y.season_year) AS season_year FROM core.provider_squads y
    WHERE y.provider = 'transfermarkt' AND y.club_key = i.provider_key AND y.season_year IN (m.season_id, m.season_id - 1)
      AND (y.absent_since IS NULL OR y.absent_since > m.day)
  ) c
  JOIN core.provider_squads q ON q.provider = 'transfermarkt' AND q.club_key = i.provider_key AND q.season_year = c.season_year
    AND (q.absent_since IS NULL OR q.absent_since > m.day)
  LEFT JOIN LATERAL (
    SELECT j.entity_id AS player_key FROM core.absence_squad_links j
    WHERE j.entity_type = 'player' AND j.provider_key = q.player_key
    LIMIT 1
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
    SELECT j.provider_key FROM core.absence_squad_links j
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

-- Same output and eligibility as 181, with match-local appearance checks.
CREATE OR REPLACE VIEW api.match_absences AS
WITH settings AS (SELECT 45 AS fresh_days)
SELECT s.match_key, s.day, s.side, s.team_key, s.player_key, s.player_id, s.name, s.image_url, s.role, e.kind, e.label,
  e.start_date, e.end_date, e.matches_missed, e.competition_code, e.competition_id, e.competition_name, e.read_on
FROM api.match_absence_players s
CROSS JOIN settings st
JOIN core.matches m ON m.id = s.match_key
JOIN core.competition_seasons cs ON cs.id = m.competition_season_id AND cs.season_id = m.season_id
CROSS JOIN LATERAL (
  SELECT i.kind::text AS kind, i.label, i.start_date, i.end_date, i.matches_missed::integer AS matches_missed,
    NULL::text AS competition_code, NULL::text AS competition_id, NULL::text AS competition_name, s.injuries_read_at::date AS read_on
  FROM core.player_injuries i
  WHERE i.player_id = s.player_key AND i.source = 'transfermarkt' AND s.injuries_read_at IS NOT NULL
    AND i.absent_since IS NULL AND i.start_date <= s.day
    AND (i.end_date >= s.day
         OR (i.end_date IS NULL AND s.injuries_read_at::date >= s.day - st.fresh_days
             AND NOT EXISTS (SELECT 1 FROM core.player_match_stats ms
                             JOIN core.matches mm ON mm.id = ms.match_id AND mm.season_id = ms.season_id
                             WHERE ms.player_id = s.player_key AND ms.season_id >= extract(year FROM i.start_date)::int - 1
                               AND ms.minutes_played > 0 AND mm.match_date > i.start_date AND mm.match_date < s.day)))
  UNION ALL
  SELECT 'suspension', u.label, u.start_date, u.end_date, u.matches_missed::integer, u.competition_code,
    api.public_id('competition', u.competition_id), c.name, s.suspensions_read_at::date
  FROM core.player_suspensions u
  JOIN core.competitions c ON c.id = u.competition_id
  WHERE u.player_id = s.player_key AND u.source = 'transfermarkt' AND s.suspensions_read_at IS NOT NULL AND NOT s.is_national
    AND u.absent_since IS NULL AND u.competition_id = cs.competition_id AND u.start_date <= s.day
    AND (u.end_date >= s.day OR (u.end_date IS NULL AND s.suspensions_read_at::date >= s.day - st.fresh_days))
) e
WHERE s.player_key IS NOT NULL
  -- Keep the two appearance checks correlated to m so the executor prunes
  -- partitions by season before looking for players. The open-injury check
  -- above deliberately includes other seasons.
  AND NOT EXISTS (SELECT 1 FROM core.lineup_players lp
                  WHERE lp.season_id = m.season_id AND lp.match_id = m.id AND lp.player_id = s.player_key OFFSET 0)
  AND NOT EXISTS (SELECT 1 FROM core.player_match_stats ms
                  WHERE ms.season_id = m.season_id AND ms.match_id = m.id AND ms.player_id = s.player_key AND ms.minutes_played > 0 OFFSET 0);
