-- vega:online
-- The teams of the round published too early are made again, with their Player of the Season race (docs/calculs/09-audit-2026-11/FAILURE_MODES.md
-- §100): 97 on 30 December 2026, 51 of them from a single match. This lists their rounds; the night makes each team again once the new one is
-- ready (backend/vega/rounds.py, withdraw_unfounded), and the page keeps the one it has until then.
SET LOCAL lock_timeout = '3s';

-- The closed rounds whose team is to be made again, once. To rewrite a published team is the owner's decision: only a migration can add a line
-- here, and the night takes it off when it publishes the new team. Not agg.withdrawn_round_teams: the code this Deploy replaces reads it too,
-- takes its rounds for ones without a team, and would publish the same teams again. Without a foreign key, as that one.
CREATE TABLE agg.round_teams_to_remake (
  competition_season_id integer NOT NULL,
  round_key text NOT NULL,
  PRIMARY KEY (competition_season_id, round_key)
);
CREATE TRIGGER archive_removed_competition_season_id BEFORE INSERT OR UPDATE OF competition_season_id ON agg.round_teams_to_remake FOR EACH ROW
  WHEN (NEW.competition_season_id IS NOT NULL) EXECUTE FUNCTION ops.reject_removed_archive_reference('edition', 'competition_season_id');
REVOKE INSERT, UPDATE ON agg.round_teams_to_remake FROM vega_calc;

-- Too early: more than one in five of the round's matches on time were not over at its closure. As in rounds.py, a match counts in the round it is
-- in today, by name or by week without one (from Tuesday 12:00 UTC); it is on time up to four days after the median kick-off, and lasts two hours.
INSERT INTO agg.round_teams_to_remake
SELECT r.competition_season_id, r.round_key
FROM agg.league_rounds r
CROSS JOIN LATERAL (
  SELECT array_agg(k.kickoff) AS kickoffs, percentile_disc(0.5) WITHIN GROUP (ORDER BY k.kickoff) AS median
  FROM agg.league_round_matches l
  JOIN core.matches m ON m.id = l.match_id AND m.season_id = r.season_id AND m.competition_season_id = r.competition_season_id
  CROSS JOIN LATERAL (SELECT coalesce(m.kickoff_at, m.match_date::timestamp AT TIME ZONE 'UTC') AS kickoff) k
  WHERE l.competition_season_id = r.competition_season_id AND l.round_key = r.round_key AND m.status = 'finished'
    AND r.round_key = coalesce('r' || m.round_id,
                               to_char(date_trunc('week', k.kickoff AT TIME ZONE 'UTC' - interval '36 hours') + interval '1 day', '"w"YYYY-MM-DD'))) own
WHERE r.status <> 'open'
  AND EXISTS (SELECT 1 FROM agg.round_teams t WHERE t.competition_season_id = r.competition_season_id AND t.round_key = r.round_key)
  AND (SELECT count(*) FILTER (WHERE kickoff > r.closed_at - interval '2 hours') > 0.2 * count(*)
       FROM unnest(own.kickoffs) kickoff WHERE kickoff <= own.median + interval '96 hours');
