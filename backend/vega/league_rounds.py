"""Round membership shared by league tables and projections (FAILURE_MODES_MATCH_WITHOUT_ROUND.md)."""

LEAGUE_ROUND = "r.stage IN ('regular', 'group') AND r.name !~* '(final|bronze|third place|3rd place)'"


def weeks(editions):
    """Dates within seven days of a known round in the edition and no known league round."""
    return f"""weeks AS MATERIALIZED (
  SELECT d.edition, d.day + n AS day FROM (
    SELECT DISTINCT m.competition_season_id AS edition, m.match_date AS day, {LEAGUE_ROUND} AS league
    FROM core.matches m JOIN core.rounds r ON r.id = m.round_id
    WHERE m.competition_season_id {editions} AND m.match_date IS NOT NULL
  ) d CROSS JOIN generate_series(-7, 7) n GROUP BY 1, 2 HAVING NOT bool_or(d.league)
)"""


BY_ROUND = f"""CASE WHEN r.id IS NOT NULL THEN {LEAGUE_ROUND}
         ELSE coalesce((m.competition_season_id, m.match_date) NOT IN (SELECT w.edition, w.day FROM weeks w), true) END"""
