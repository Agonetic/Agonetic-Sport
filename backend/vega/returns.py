"""Coming back from an absence (returns-v3): Transfermarkt injury/suspension anchoring,
club-match-indexed recovery curves (including 0-minute DNPs between appearances), and
separate outfield vs goalkeeper curves.

Strictly as-of safe: only absences whose `start_date <= return_date` and overlapping
`[left, back]` anchor a return; future injuries never leak into historical returns.
"""

from bisect import bisect_left, bisect_right
from collections import defaultdict, deque
from datetime import timedelta

MODEL_VERSION = "returns-v3"
MIN_DAYS = 30
MIN_MISSED = 4  # club matches between the two appearances
BEFORE = 8  # appearances before the absence that give the usual minutes
MIN_BEFORE = 4
MATCHES_BACK = 8  # the curve's length in club matches
MIN_RETURNS = 30  # returns below which a point of the curve is not kept
WINDOW = timedelta(days=800)  # appearances read
RECENT = timedelta(days=90)  # a return older than this is no longer shown on a player
BUCKETS = (("30_59", 30, 60), ("60_119", 60, 120), ("120_plus", 120, 100000))


def bucket(days):
    for name, low, high in BUCKETS:
        if low <= days < high:
            return name
    return None


def role_group_of(role):
    return "goalkeeper" if role == "goalkeeper" else "outfield"


def _day(match):
    # A fixture has a (day, slot) key when its identity is known. The pure
    # steps also accept calendars of dates alone.
    return match[0] if isinstance(match, tuple) else match


def _absence_source(left, back, absences):
    """Classify the absence over [left, back] using strictly as-of verified absences
    [(kind, start_date, end_date_or_None)] where start_date <= back and the absence
    overlaps [left, back]. Injury takes priority over suspension, else lineup_gap."""
    if not absences:
        return "lineup_gap"
    found = None
    for kind, start, end in absences:
        if start is None or start > back:
            continue
        if end is not None and end < left:
            continue
        if kind == "injury":
            return "injury"
        if kind == "suspension":
            found = "suspension"
    return found or "lineup_gap"


def returns_of(appearances, team_dates, absences=None):
    """A player's returns from absence. `appearances`: [(date, team, minutes)] in order;
    `team_dates`: {team: sorted dates of its matches}; `absences`: optional verified
    [(kind, start_date, end_date)] from Transfermarkt injuries/suspensions. Each return:
    {"index", "days", "missed", "team", "left", "back", "usual", "absence_source"}."""
    out = []
    for i in range(1, len(appearances)):
        (before_match, team, _), (return_match, team_back, _) = appearances[i - 1], appearances[i]
        left, back = _day(before_match), _day(return_match)
        days = (back - left).days
        if team != team_back or days < MIN_DAYS:
            continue
        dates = team_dates.get(team, ())
        missed = bisect_left(dates, return_match) - bisect_right(dates, before_match)
        if missed < MIN_MISSED:
            continue
        before = [minutes for _, t, minutes in appearances[max(0, i - BEFORE):i] if t == team]
        if len(before) < MIN_BEFORE:
            continue
        out.append({
            "index": i,
            "days": days,
            "missed": missed,
            "team": team,
            "left": left,
            "back": back,
            "usual": sum(before) / len(before),
            "absence_source": _absence_source(left, back, absences),
        })
    return out


def _club_match_minutes(appearances, ret, stop_index, team_dates, *, end_day=None):
    """Sequence of up to MATCHES_BACK club-match minutes starting at `ret['back']`,
    counting 0.0 for club matches in between appearances (or trailing through `end_day`
    for active returns) where the player did not feature (DNP).
    Same-day club doubleheaders consume one appearance per match slot without double-counting."""
    team = ret["team"]
    by_match = defaultdict(deque)
    first = appearances[ret["index"]][0]
    last = first
    for j in range(ret["index"], stop_index):
        match, t, mins = appearances[j]
        if t != team:
            break
        by_match[match].append(float(mins))
        last = match
    dates = team_dates.get(team, ())
    start_pos = bisect_left(dates, first)
    if start_pos >= len(dates) or dates[start_pos] != first:
        # Fallback when team_dates omits exact dates
        out = []
        for k in range(MATCHES_BACK):
            j = ret["index"] + k
            if j >= stop_index or appearances[j][1] != team:
                break
            out.append(float(appearances[j][2]))
        return out
    out = []
    for k in range(MATCHES_BACK):
        pos = start_pos + k
        if pos >= len(dates):
            break
        d = dates[pos]
        if d > last and (end_day is None or _day(d) > end_day):
            break
        q = by_match.get(d)
        out.append(q.popleft() if q else 0.0)
    return out


def curve(players, team_dates, *, roles=None, absences=None, split_by_role=False):
    """Club-match-indexed recovery curve.
    When `split_by_role=False` (default): `{(bucket, match_no): (returns, minutes, usual)}`.
    When `split_by_role=True`: `{(bucket, match_no, role_group): (returns, minutes, usual)}`."""
    roles = roles or {}
    sums = defaultdict(lambda: [0, 0.0, 0.0])
    for player, appearances in players.items():
        group = role_group_of(roles.get(player))
        found = returns_of(appearances, team_dates)
        for n, ret in enumerate(found):
            name = bucket(ret["days"])
            stop = found[n + 1]["index"] if n + 1 < len(found) else len(appearances)
            seq = _club_match_minutes(appearances, ret, stop, team_dates)
            for k, mins in enumerate(seq):
                key = (name, k + 1, group) if split_by_role else (name, k + 1)
                entry = sums[key]
                entry[0] += 1
                entry[1] += mins
                entry[2] += ret["usual"]
    return {key: (count, minutes / count, usual / count) for key, (count, minutes, usual) in sums.items() if count >= MIN_RETURNS}


def curve_by_role(players, team_dates, *, roles=None, absences=None):
    """Club-match-indexed recovery curves split by role_group ('outfield' vs 'goalkeeper'):
    {(bucket, match_no, role_group): (returns, mean_minutes, mean_usual)}."""
    return curve(players, team_dates, roles=roles, absences=absences, split_by_role=True)


def current(appearances, team_dates, today, *, absences=None, role=None):
    """The return a player is in the middle of, or None: his last absence, when he came back
    less than RECENT ago and has played MATCHES_BACK club matches or fewer since."""
    if appearances and _day(appearances[-1][0]) > today:
        appearances = appearances[:bisect_right(appearances, today, key=lambda a: _day(a[0]))]
    found = returns_of(appearances, team_dates, absences=absences)
    if not found:
        return None
    last = found[-1]
    since = appearances[last["index"]:]
    if any(team != last["team"] for _, team, _ in since) or today - last["back"] > RECENT:
        return None
    dates = team_dates.get(last["team"], ())
    first = since[0][0]
    start_pos = bisect_left(dates, first)
    end_pos = bisect_right(dates, today, key=_day)
    if start_pos < len(dates) and dates[start_pos] == first:
        club_matches_since = max(len(since), end_pos - start_pos)
    else:
        club_matches_since = len(since)
    if club_matches_since > MATCHES_BACK:
        return None
    seq = _club_match_minutes(appearances, last, len(appearances), team_dates, end_day=today)
    return {
        **last,
        "bucket": bucket(last["days"]),
        "matches_back": len(seq),
        "minutes_back": sum(seq) / len(seq) if seq else 0.0,
        "role_group": role_group_of(role),
    }


APPEARANCES = """
SELECT s.player_id, s.match_id, s.team_id, s.minutes_played
FROM core.player_match_stats s
JOIN core.teams t ON t.id = s.team_id AND t.is_national IS NOT TRUE
WHERE s.season_id = ANY(%(seasons)s) AND s.match_id = ANY(%(matches)s) AND s.minutes_played > 0"""
TEAM_DATES = """
SELECT season_id, id, home_team_id, away_team_id, coalesce((kickoff_at AT TIME ZONE 'UTC')::date, match_date) AS day
FROM core.matches
WHERE status = 'finished' AND coalesce((kickoff_at AT TIME ZONE 'UTC')::date, match_date) BETWEEN %(since)s AND %(today)s
ORDER BY day, kickoff_at NULLS LAST, id"""
ABSENCES = """
SELECT player_id, kind, start_date, end_date FROM (
  SELECT player_id, 'injury' AS kind, start_date, end_date FROM core.player_injuries WHERE source = 'transfermarkt'
  UNION ALL
  SELECT player_id, 'suspension', start_date, end_date FROM core.player_suspensions WHERE source = 'transfermarkt'
) a
WHERE start_date <= %(today)s AND (end_date IS NULL OR end_date >= %(since)s)
  AND NOT EXISTS (SELECT 1 FROM ops.provider_links l WHERE l.entity_type = 'player' AND l.provider = 'transfermarkt'
                  AND l.entity_id = a.player_id AND l.quarantined_at IS NOT NULL)"""
ROLES = """
SELECT DISTINCT ON (player_id) player_id, position
FROM agg.player_level
ORDER BY player_id, season_id DESC"""

PUBLISH_CURVES = """
MERGE INTO agg.return_curves c
USING unnest(%s::text[], %s::smallint[], %s::text[], %s::integer[], %s::real[], %s::real[], %s::text[])
  AS v(bucket, match_no, role_group, returns, minutes, usual_minutes, version)
ON (c.bucket, c.match_no, c.role_group) = (v.bucket, v.match_no, v.role_group)
WHEN MATCHED AND (c.returns, c.minutes, c.usual_minutes, c.version)
  IS DISTINCT FROM (v.returns, v.minutes, v.usual_minutes, v.version)
THEN UPDATE SET returns=v.returns, minutes=v.minutes, usual_minutes=v.usual_minutes, version=v.version, computed_at=now()
WHEN NOT MATCHED THEN INSERT (bucket, match_no, role_group, returns, minutes, usual_minutes, version)
  VALUES (v.bucket, v.match_no, v.role_group, v.returns, v.minutes, v.usual_minutes, v.version)
WHEN NOT MATCHED BY SOURCE THEN DELETE"""
PUBLISH_PLAYERS = """
MERGE INTO agg.player_returns p
USING unnest(%s::integer[], %s::integer[], %s::date[], %s::date[], %s::integer[], %s::integer[], %s::smallint[],
             %s::text[], %s::real[], %s::real[], %s::text[], %s::text[])
  AS v(player_id, team_id, absent_from, returned_on, days, matches_missed, matches_back, bucket,
       usual_minutes, minutes_back, absence_source, role_group)
ON p.player_id = v.player_id
WHEN MATCHED AND (p.team_id, p.absent_from, p.returned_on, p.days, p.matches_missed, p.matches_back,
                  p.bucket, p.usual_minutes, p.minutes_back, p.absence_source, p.role_group) IS DISTINCT FROM
                 (v.team_id, v.absent_from, v.returned_on, v.days, v.matches_missed, v.matches_back,
                  v.bucket, v.usual_minutes, v.minutes_back, v.absence_source, v.role_group)
THEN UPDATE SET (team_id, absent_from, returned_on, days, matches_missed, matches_back, bucket,
                 usual_minutes, minutes_back, absence_source, role_group) =
                (v.team_id, v.absent_from, v.returned_on, v.days, v.matches_missed, v.matches_back, v.bucket,
                 v.usual_minutes, v.minutes_back, v.absence_source, v.role_group)
WHEN NOT MATCHED THEN INSERT (player_id, team_id, absent_from, returned_on, days, matches_missed, matches_back,
                              bucket, usual_minutes, minutes_back, absence_source, role_group)
  VALUES (v.player_id, v.team_id, v.absent_from, v.returned_on, v.days, v.matches_missed, v.matches_back,
          v.bucket, v.usual_minutes, v.minutes_back, v.absence_source, v.role_group)
WHEN NOT MATCHED BY SOURCE THEN DELETE"""


def refresh(conn, today):
    """Learn the role-split curves from the last WINDOW with verified Transfermarkt absences
    and note the players coming back now; returns (points of the curve, players coming back)."""
    # Serialize readers as well as publishers without keeping a transaction open during computation.
    if not conn.execute("SELECT pg_try_advisory_lock(hashtextextended('agg.player_returns', 0))").fetchone()[0]:
        raise RuntimeError("player return refresh already running")
    try:
        return _refresh(conn, today)
    finally:
        if not conn.closed:
            conn.execute("SELECT pg_advisory_unlock(hashtextextended('agg.player_returns', 0))")


def _refresh(conn, today):
    window = {"since": today - WINDOW, "today": today}
    slots, seasons = {}, set()
    team_dates = defaultdict(list)
    for rank, (season, match, home, away, day) in enumerate(conn.execute(TEAM_DATES, window)):
        seasons.add(season)
        slots[match] = (day, rank)
        for team in (home, away):
            if team is not None:
                team_dates[team].append(slots[match])
    players = defaultdict(list)
    for player, match, team, minutes in conn.execute(APPEARANCES, {"seasons": sorted(seasons), "matches": list(slots)}):
        players[player].append((slots[match], team, minutes))
    for appearances in players.values():
        appearances.sort()
    absences = defaultdict(list)
    for player, kind, start_d, end_d in conn.execute(ABSENCES, window):
        absences[player].append((kind, start_d, end_d))
    roles = dict(conn.execute(ROLES).fetchall())
    points = curve(players, team_dates, roles=roles, split_by_role=True)
    coming_back = [
        (player, state["team"], state["left"], state["back"], state["days"], state["missed"], state["matches_back"],
         state["bucket"], state["usual"], state["minutes_back"], state["absence_source"], state["role_group"])
        for player, appearances in players.items()
        for state in [current(appearances, team_dates, today, absences=absences.get(player), role=roles.get(player))]
        if state
    ]
    curves = [(*key, *point, MODEL_VERSION) for key, point in points.items()]
    with conn.transaction():
        conn.execute(PUBLISH_CURVES, [list(col) for col in zip(*curves)] if curves else [None] * 7)
        conn.execute(PUBLISH_PLAYERS, [list(col) for col in zip(*coming_back)] if coming_back else [None] * 12)
    return len(points), len(coming_back)
