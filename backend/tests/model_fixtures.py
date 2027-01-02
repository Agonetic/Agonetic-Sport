"""Synthetic league inputs for the model refresh tests and their independent audits."""

STATS = ["goals", "assists", "total_shots", "shots_on_target", "accurate_passes", "touches", "tackles", "interceptions",
         "clearances", "recoveries", "duels_won", "duels_lost", "dribbles_succeeded", "chances_created"]


def embedding_inputs():
    """Columns and SQL values for a forward and a defender, varied a little by the series index g."""
    forward = [0.5, 0.2, 3, 1.2, 20, 40, 0.5, 0.3, 0.2, 2, 3, 4, 2.5, 1.5]
    defender = [0.05, 0.05, 0.4, 0.1, 55, 70, 2.5, 2, 4.5, 6, 5, 3, 0.3, 0.3]
    values = ", ".join(f"round((CASE WHEN mod(g, 2) = 0 THEN {f} ELSE {d} END) * 20 * (0.85 + mod(g * {7 + i}, 30) / 100.0))::int, 1800"
                       for i, (f, d) in enumerate(zip(forward, defender, strict=True)))
    columns = ", ".join(f"{key}_sum, {key}_min" for key in STATS)
    return columns, values


# One in five a header, one in ninety-seven a penalty. A closer shot is more often a goal.
SHOTS = """INSERT INTO core.shots(season_id, match_id, shot_no, x, y, outcome, situation, body_part, is_own_goal)
SELECT %(season)s::smallint, (%(matches)s::int[])[1 + mod(g, %(n)s)], 1000 + g / %(n)s, 105 - (1 + mod(g, 30)), 34 + (mod(g, 7) - 3) * 3,
  (CASE WHEN mod(g, 97) = 0 THEN (CASE WHEN mod(g, 4) = 0 THEN 'miss' ELSE 'goal' END)
        WHEN mod(g * 7919, 1000) / 1000.0 < exp(-(1 + mod(g, 30)) / 8.0) THEN 'goal' ELSE 'miss' END)::core.shot_outcome,
  (CASE WHEN mod(g, 97) = 0 THEN 'penalty' ELSE (ARRAY['regular_play','from_corner','set_piece','fast_break','free_kick','throw_in_set_piece','individual_play'])[1 + mod(g, 7)] END)::core.shot_situation,
  (CASE WHEN mod(g, 5) = 0 THEN 'header' WHEN mod(g, 211) = 0 THEN 'other' ELSE 'right_foot' END)::core.body_part, false
FROM generate_series(%(first)s::int, %(last)s::int) g"""


def shots_in(db, season, matches, first, count):
    db.execute(SHOTS, {"season": season, "matches": matches, "n": len(matches), "first": first, "last": first + count - 1})
