-- vega:online
-- A Team of the Round built on matches the source had not followed is taken away (docs/calculs/09-audit-2026-11/FAILURE_MODES.md
-- §100): on 30 December 2026, matchdays 8 to 18 of the German 3. Liga. The rule is backend/vega/rounds.py's (withdraw_unfounded),
-- which runs it every night. It runs once here because it looks for matches without a grade: were their data to come back between
-- this Deploy and the night, the players' run would grade them first and the false teams would stay.
SET LOCAL lock_timeout = '3s';

-- The closed rounds whose team was taken away, the only ones a later pass may give a team again. Without a foreign key, which
-- would lock the table it names: an edition removed by a reviewed plan is refused (141_archive_removal_guards.sql).
CREATE TABLE agg.withdrawn_round_teams (
  competition_season_id integer NOT NULL,
  round_key text NOT NULL,
  withdrawn_at timestamptz NOT NULL,
  PRIMARY KEY (competition_season_id, round_key)
);
CREATE TRIGGER archive_removed_competition_season_id BEFORE INSERT OR UPDATE OF competition_season_id ON agg.withdrawn_round_teams FOR EACH ROW
  WHEN (NEW.competition_season_id IS NOT NULL) EXECUTE FUNCTION ops.reject_removed_archive_reference('edition', 'competition_season_id');
GRANT SELECT, INSERT, DELETE ON agg.withdrawn_round_teams TO vega_calc;

INSERT INTO agg.withdrawn_round_teams
SELECT r.competition_season_id, r.round_key, now()
FROM (SELECT DISTINCT t.competition_season_id, t.round_key FROM agg.round_teams t
      WHERE NOT EXISTS (SELECT 1 FROM agg.player_match_grades g WHERE g.season_id = t.season_id AND g.match_id = t.match_id)) d
JOIN agg.league_rounds r ON r.competition_season_id = d.competition_season_id AND r.round_key = d.round_key
JOIN agg.league_round_matches l ON l.competition_season_id = r.competition_season_id AND l.round_key = r.round_key
JOIN core.matches m ON m.id = l.match_id AND m.season_id = r.season_id
WHERE m.status = 'finished' AND coalesce(m.kickoff_at, m.match_date::timestamp AT TIME ZONE 'UTC') < r.closed_at
GROUP BY r.competition_season_id, r.round_key
HAVING count(*) FILTER (WHERE EXISTS (SELECT 1 FROM agg.player_match_grades g WHERE g.season_id = m.season_id AND g.match_id = m.id)) < 0.8 * count(*);

DELETE FROM agg.round_teams t USING agg.withdrawn_round_teams w
WHERE t.competition_season_id = w.competition_season_id AND t.round_key = w.round_key;
