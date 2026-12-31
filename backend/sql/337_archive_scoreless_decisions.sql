-- vega:online
-- A scorers-only edition cannot have a goal row for a direct, scoreless
-- shoot-out. Expose a list entry without turning it into an archive-owned
-- fixture, a scorer record or a second canonical public match.
SET LOCAL lock_timeout = '3s';

CREATE VIEW api.archive_scoreless_decisions AS
WITH disputes AS (
  SELECT entity_type,entity_id,provider,provider_key FROM ops.identity_guard_blocks
  WHERE entity_type IN ('match','competition','team')
)
SELECT m.season_id, m.id AS match_id, se.label AS season, api.public_id('match',m.id) AS key, NULL::integer AS position,
  cs.archive_key AS competition_id, cs.archive_name AS competition, cs.archive_country AS country,
  m.match_date AS date, m.date_unverified, r.name AS round, coalesce(m.home_team_name,h.name) AS team1,
  coalesce(m.away_team_name,a.name) AS team2, m.home_score, m.away_score, m.home_score_et, m.away_score_et,
  m.home_penalty_score, m.away_penalty_score, m.decided_on_penalties, m.status::text AS status, m.note, m.is_neutral,
  0::integer AS goal_count, m.home_score_90, m.away_score_90
FROM core.competition_seasons cs
JOIN core.seasons se ON se.id=cs.season_id
JOIN core.matches m ON m.competition_season_id=cs.id AND m.season_id=cs.season_id
JOIN core.teams h ON h.id=m.home_team_id AND h.merged_into IS NULL
JOIN core.teams a ON a.id=m.away_team_id AND a.merged_into IS NULL
LEFT JOIN core.rounds r ON r.id=m.round_id
JOIN ops.family_provenance s ON s.match_id=m.id AND s.family='summary' AND s.provider='opta'
WHERE cs.archive_key LIKE 'g:%' AND cs.cup_key IS NULL AND nullif(btrim(cs.archive_name),'') IS NOT NULL
  AND m.source='opta' AND m.archive_key IS NULL AND m.status='finished' AND m.date_unverified IS NOT TRUE
  AND m.match_date IS NOT NULL AND m.home_team_id<>m.away_team_id
  AND (m.round_id IS NULL OR r.competition_season_id=cs.id)
  AND nullif(btrim(coalesce(m.home_team_name,h.name)),'') IS NOT NULL
  AND nullif(btrim(coalesce(m.away_team_name,a.name)),'') IS NOT NULL
  AND btrim(coalesce(m.home_team_name,h.name))<>btrim(coalesce(m.away_team_name,a.name))
  AND (m.home_score,m.away_score,m.home_score_90,m.away_score_90)=(0,0,0,0)
  AND coalesce(m.home_score_ht,0)=0 AND coalesce(m.away_score_ht,0)=0 AND m.decided_on_penalties IS NOT FALSE
  AND m.home_score_et IS NULL AND m.away_score_et IS NULL AND m.computed_shootout IS NULL
  AND m.home_penalty_score>=0 AND m.away_penalty_score>=0 AND m.home_penalty_score<>m.away_penalty_score
  -- Same five-kick and sudden-death boundaries as reviewed_results._reachable_kicks.
  AND abs(m.home_penalty_score::integer-m.away_penalty_score) <=
      greatest(1,least(3,7-greatest(m.home_penalty_score,m.away_penalty_score)))
  AND EXISTS (SELECT 1 FROM core.matches e WHERE e.competition_season_id=cs.id AND e.archive_key LIKE 'g:%')
  AND NOT EXISTS (SELECT 1 FROM core.matches e WHERE e.competition_season_id=cs.id
                  AND e.archive_key IS NOT NULL AND e.archive_key NOT LIKE 'g:%')
  AND NOT EXISTS (SELECT 1 FROM core.matches e WHERE e.season_id=m.season_id AND e.archive_key=api.public_id('match',m.id))
  AND NOT EXISTS (SELECT 1 FROM core.archive_match_attestations x WHERE x.match_id=m.id OR x.former_id=m.id)
  AND NOT EXISTS (SELECT 1 FROM core.match_redirects x WHERE x.old_match_id=m.id OR x.match_id=m.id)
  AND NOT EXISTS (SELECT 1 FROM core.team_side_corrections x WHERE x.match_id=m.id)
  AND NOT EXISTS (SELECT 1 FROM core.match_score_selections x WHERE x.match_id=m.id)
  AND NOT EXISTS (SELECT 1 FROM core.provider_ids p WHERE p.entity_type='match' AND p.entity_id=m.id AND p.provider='pitchapi')
  AND api.internal_id('match',api.public_id('match',m.id))=m.id
  AND (SELECT 1 FROM core.match_events e WHERE e.season_id=m.season_id AND e.match_id=m.id
       AND e.event_type='goal' AND e.period IS DISTINCT FROM 'penalties' LIMIT 1) IS NULL
  -- Another representation, including an archive alias with wholly different
  -- club ids, must win. Two separate decisions on the same day can coexist.
  AND NOT EXISTS (
    SELECT 1 FROM core.matches o
    LEFT JOIN core.teams oh ON oh.id=o.home_team_id
    LEFT JOIN core.teams oa ON oa.id=o.away_team_id
    WHERE o.competition_season_id=cs.id AND o.id<>m.id
      AND o.match_date BETWEEN m.match_date-1 AND m.match_date+1
      AND (o.home_team_id IN (h.id,a.id) OR o.away_team_id IN (h.id,a.id)
        OR (coalesce(o.home_team_name,oh.name),coalesce(o.away_team_name,oa.name)) IN
             ((coalesce(m.home_team_name,h.name),coalesce(m.away_team_name,a.name)),
              (coalesce(m.away_team_name,a.name),coalesce(m.home_team_name,h.name)))
        OR (o.home_score=0 AND o.away_score=0 AND
          (o.archive_key IS NOT NULL OR (o.match_date=m.match_date AND o.source<>'opta' AND
            (o.home_penalty_score,o.away_penalty_score) IN
              ((m.home_penalty_score,m.away_penalty_score),(m.away_penalty_score,m.home_penalty_score)))))))
  -- Require the original, still-current keys for the match, its competition
  -- and both teams. No fuzzy name join and no new ownership claim on read.
  AND 4=(
    SELECT count(*) FROM (VALUES ('match'::core.entity_type,m.id),('competition',cs.competition_id),
                                 ('team',h.id),('team',a.id)) k(kind,id)
    JOIN core.provider_ids p ON p.entity_type=k.kind AND p.entity_id=k.id AND p.provider='opta' AND p.is_current
    JOIN ops.identity_baseline_keys b USING(entity_type,provider,provider_key,entity_id)
    WHERE b.is_current AND NOT b.withheld AND NOT b.redirected
      AND NOT EXISTS (SELECT 1 FROM disputes g WHERE g.entity_type=k.kind AND g.entity_id=k.id)
      AND NOT EXISTS (SELECT 1 FROM core.provider_ids other
                      JOIN disputes g USING(entity_type,provider,provider_key)
                      WHERE other.entity_type=k.kind AND other.entity_id=k.id)
      AND NOT EXISTS (SELECT 1 FROM ops.identity_review j WHERE j.entity_type=k.kind AND j.provider='opta'
                       AND j.provider_key=p.provider_key AND j.status='ignored')
      AND NOT EXISTS (SELECT 1 FROM ops.native_identity_conflicts j WHERE j.entity_type=k.kind AND j.provider='opta'
                       AND j.provider_key=p.provider_key)
      AND NOT EXISTS (SELECT 1 FROM ops.native_identity_candidates j WHERE j.entity_type=k.kind
                       AND j.provider_key=p.provider_key AND j.reason='contradictory_lineup')
      AND NOT EXISTS (SELECT 1 FROM ops.native_identity_additions j WHERE j.entity_type=k.kind AND j.provider='opta'
                       AND j.provider_key=p.provider_key AND j.retired_at IS NOT NULL)
  );

GRANT SELECT ON api.archive_scoreless_decisions TO vega_read;
