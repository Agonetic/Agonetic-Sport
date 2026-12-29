-- vega:online
-- What the last six months' matches were refused. Asked within a day of the kick-off, it was asked too early: due once more now.
-- Asked later, it is only written down (docs/FAILURE_MODES_MISSING_DATA.md).
INSERT INTO ops.missing_match_data(match_id, family, reason, requests, first_missing_at, last_request_at, next_request_at)
SELECT m.id, s.family, 'unavailable', 1, s.last_attempt_at, s.last_attempt_at,
       CASE WHEN s.last_attempt_at < m.kickoff_at + interval '24 hours' THEN now() END
FROM core.matches m
JOIN core.competition_seasons cs ON cs.id = m.competition_season_id AND cs.archive_key IS NULL AND cs.cup_key IS NULL
JOIN ops.family_state s ON s.match_id = m.id AND s.status = 'unavailable' AND s.family NOT IN ('summary', 'h2h') AND s.last_attempt_at IS NOT NULL
WHERE m.status = 'finished' AND m.kickoff_at >= now() - interval '6 months' AND m.kickoff_at < now()
  AND NOT EXISTS (SELECT 1 FROM ops.family_provenance o WHERE o.match_id = m.id AND o.family = s.family AND o.provider = 'opta')
ON CONFLICT (match_id, family) DO NOTHING;
