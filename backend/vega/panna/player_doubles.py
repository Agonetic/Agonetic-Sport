"""A player stored under two records is one player (docs/audits/2026-12-28/FAILURE_MODES_PLAYER_TWO_RECORDS.md).

PitchAPI has a club's league, Opta its cups too. A cup round brings players whom the import does not recognise: each gets a record of
his own, and the site shows him twice. The proof is the shirt: one club, one season, one number, and names that agree. Every night,
after the clubs and the matches held twice, `reconcile.repair_duplicate_players` joins the pairs this module proves, and no other."""

from collections import Counter, defaultdict
import json

from . import fixture_doubles
from .reconcile import _find_opta_colisted_pairs, _find_shirt_conflict_pairs, _player_names_compatible, repair_duplicate_players

PLAYED = 60  # days: a season with a match since then is read (PD-9)
AT_MOST = 120  # players joined in one run (PD-8): 51 new ones in December 2026

_WORN = """
WITH keyed AS (
  SELECT entity_id AS id, bool_or(provider = 'pitchapi') AS ours FROM core.provider_ids
  WHERE entity_type = 'player' AND is_current AND provider IN ('pitchapi', 'opta') GROUP BY 1 HAVING count(DISTINCT provider) = 1
), worn AS (
  SELECT DISTINCT l.season_id, l.team_id, l.shirt_number, l.player_id, k.ours FROM core.lineup_players l
  JOIN keyed k ON k.id = l.player_id JOIN core.players p ON p.id = l.player_id AND p.merged_into IS NULL
  WHERE l.season_id = ANY(%s) AND l.team_id IS NOT NULL AND l.shirt_number > 0
)
SELECT DISTINCT gone.player_id, stays.player_id, gone.season_id, gone.team_id
FROM worn gone JOIN worn stays USING (season_id, team_id, shirt_number) WHERE stays.ours AND NOT gone.ours"""


def _agree(one, other):
    """PD-1, PD-3: the names agree, and the birth dates do not say otherwise."""
    (name, born), (known, day) = one, other
    return _player_names_compatible(name or "", known or "", same_shirt=True, allow_skeleton=True) and not (born and day and abs((born - day).days) > 1)


def _apart(conn, pairs):
    """PD-4: the pairs whose two records played two matches on one day. One match stored twice is one match when both rows give one
    club and one number; otherwise they may be two people, and nothing undoes a wrong join."""
    played = defaultdict(lambda: defaultdict(dict))
    for player, day, match, *said in conn.execute(
            """SELECT s.player_id, m.match_date, m.id, m.home_team_id, m.away_team_id, s.team_id, nullif(l.shirt_number, 0)
               FROM core.player_match_stats s JOIN core.matches m ON m.id = s.match_id AND m.season_id = s.season_id
               LEFT JOIN core.lineup_players l ON l.season_id = s.season_id AND l.match_id = s.match_id AND l.player_id = s.player_id
               WHERE s.player_id = ANY(%s) AND s.minutes_played > 0 AND m.match_date IS NOT NULL""", (sorted({p for pair in pairs for p in pair}),)).fetchall():
        played[player][day][match] = match if None in said else tuple(said)
    return {(a, b) for a, b in pairs for day in played[a].keys() & played[b].keys()
            if played[a][day].keys() != played[b][day].keys() and set(played[a][day].values()) != set(played[b][day].values())}


def find_player_doubles(conn):
    """({record to leave: record that stays}, the pairs with the same number and names that agree, and one reason to doubt)."""
    seasons = [s for (s,) in conn.execute(
        "SELECT DISTINCT season_id FROM core.matches WHERE status = 'finished' AND season_id >= 2021 AND match_date >= current_date - %s", (PLAYED,)).fetchall()]
    worn = conn.execute(_WORN, (seasons,)).fetchall()
    people = {i: (name, born) for i, name, born in conn.execute(
        "SELECT id, name, birth_date FROM core.players WHERE id = ANY(%s)", (sorted({p for row in worn for p in row[:2]}),)).fetchall()}
    where = defaultdict(set)
    for gone, stays, season, club in worn:
        if _agree(people[gone], people[stays]):
            where[gone, stays].add((season, club))
    if not where:
        return {}, []
    squads = defaultdict(dict)
    asked = sorted(set().union(*where.values()))
    for season, club, player, name, born in conn.execute(
            """SELECT DISTINCT l.season_id, l.team_id, p.id, p.name, p.birth_date FROM unnest(%s::int[], %s::int[]) AS w(season_id, team_id)
               JOIN core.lineup_players l ON l.season_id = w.season_id AND l.team_id = w.team_id AND l.season_id = ANY(%s)
               JOIN core.players p ON p.id = l.player_id AND p.merged_into IS NULL""", ([s for s, _ in asked], [c for _, c in asked], seasons)).fetchall():
        squads[season, club][player] = (name, born)
    pairs = set(where)
    # PD-2: a second player of the club could be the one. PD-5: Opta names both in one match, or one match gives them two numbers.
    doubt = {(gone, stays) for gone, stays in pairs for place in where[gone, stays] for other, known in squads[place].items()
             if other not in (gone, stays) and _agree(people[gone], known)}
    doubt |= _find_opta_colisted_pairs(conn, pairs) | _find_shirt_conflict_pairs(conn, pairs) | _apart(conn, pairs)
    times = Counter(player for pair in pairs for player in pair)
    doubt |= {pair for pair in pairs if any(times[player] > 1 for player in pair)}
    return dict(sorted(pairs - doubt)), sorted(doubt)


def settle_player_doubles(conn, calc_conn=None, *, dry_run=False, at_most=None):
    """Join the records proved to be one player. The repair looks for itself: `held` names the pairs it refuses. More than `at_most`:
    `too_many`, nothing is written. A second run finds nothing, and then the repair's long search is not run."""
    pairs, unsure = find_player_doubles(conn)
    names = dict(conn.execute("SELECT id, name FROM core.players WHERE id = ANY(%s)", (sorted({p for pair in pairs.items() for p in pair}),)).fetchall())
    said = {"dry_run": dry_run, "found": len(pairs), "joined": 0, "held": [], "unsure": unsure,
            "pairs": [{"gone": gone, "stays": stays, "was": names[gone], "is": names[stays]} for gone, stays in pairs.items()]}
    if len(pairs) > (AT_MOST if at_most is None else at_most):
        return {"status": "too_many", **said}
    if not pairs:
        return {"status": "ok", **said}
    done = repair_duplicate_players(conn, calc_conn=calc_conn, dry_run=dry_run, only=pairs)
    return {**said, "status": done.get("status", "ok"), "joined": done.get("merged", 0), "held": done.get("not_found", [])}


def after_import(conn, calc_conn, result):
    """PD-10: the import is over. What fails here is counted; what it wrote stays."""
    if fixture_doubles.switched_off():
        result["player_doubles"] = {"status": "off"}
        return
    try:
        if not fixture_doubles._can_delete_agg(calc_conn or conn, require_grade_write=True):
            result["player_doubles"] = {"status": "no_calculator_access"}
            return
        done = settle_player_doubles(conn, calc_conn)
        print(json.dumps({"event": "player_doubles", **done}, default=str), flush=True)
        result["player_doubles"] = {k: done[k] for k in ("status", "found", "joined")} | {k: len(done[k]) for k in ("held", "unsure")}
        if done["status"] == "too_many":
            result["errors"], result["status"] = result.get("errors", 0) + 1, "partial"
    except Exception as error:
        print(json.dumps({"event": "player_doubles_error", "error_code": type(error).__name__.upper()[:60], "detail": str(error)[:300]}), flush=True)
        result["errors"], result["status"] = result.get("errors", 0) + 1, "partial"
