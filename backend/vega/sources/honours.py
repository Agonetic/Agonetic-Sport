"""Player honours from Wikipedia, by main's own collector (backend/archives/builders/player_honours.py,
imported as it is): a player is joined to Wikidata only when his name and an observed team
identify exactly one footballer, then his article's Honours section is read.

Among the players of the two latest seasons, by turns the most-played and the one read
longest ago (never read first), Lionel Messi always (his page shows the curated list), each
at most weekly; a player whose name gives no unique identity is not rewritten, an error
never erases.
"""

from datetime import timedelta
import os
from pathlib import Path
import re
import sys

from . import SourceError
from .wikidata import _claim_verified_id

BATCH = 4  # per hourly run: about twenty a night (schedule.GLOBAL_NIGHT_WINDOW_UTC)
PERIOD = timedelta(days=7)
RETRY = timedelta(hours=1)
FAILED = object()
MESSI = "p_1mZO3B"
SCRIPTS = Path(os.environ.get("VEGA_ARCHIVE_SCRIPTS", Path(__file__).resolve().parents[3] / "backend/archives/builders"))
QID = re.compile(r"^https://www\.wikidata\.org/wiki/(Q[1-9]\d{0,11})$")


def _collector():
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    import player_honours

    return player_honours


def collect(name, observations):
    return _collector().collect_player(name, observations)


def scopes(now):
    return {"players": RETRY}


def candidates(conn, now, limit):
    """(player id, name, observations) of the players due, Messi first."""
    # The worker writes as the collect role: no api.* function here, provider ids directly.
    messi = conn.execute(
        "SELECT entity_id FROM core.provider_ids WHERE entity_type='player' AND provider='pitchapi' AND provider_key=%s AND is_current", (MESSI,)
    ).fetchone()
    messi = messi[0] if messi else None
    rows = conn.execute(
        """WITH seasons AS (SELECT id FROM core.seasons WHERE id <= extract(year FROM %s::timestamptz) ORDER BY id DESC LIMIT 2),
           played AS (
             SELECT s.player_id, sum(s.minutes_played) AS minutes FROM core.player_match_stats s
             WHERE s.season_id IN (SELECT id FROM seasons) AND s.minutes_played > 0 GROUP BY s.player_id
           )
           SELECT p.id, p.name FROM core.players p
           LEFT JOIN played x ON x.player_id = p.id
           WHERE (x.player_id IS NOT NULL OR p.id IS NOT DISTINCT FROM %s)
             AND (p.honours_retry_at IS NULL OR p.honours_retry_at <= %s)
             AND (p.honours_checked_at IS NULL OR p.honours_checked_at < %s
                  OR (p.id IS NOT DISTINCT FROM %s AND p.honours_checked_at < %s))
           ORDER BY (p.id IS NOT DISTINCT FROM %s) DESC,
             -- Interleave the oldest retries with the most played and the longest waiting.
             least(row_number() OVER (ORDER BY p.honours_retry_at NULLS FIRST, x.minutes DESC NULLS LAST, p.id),
                   row_number() OVER (PARTITION BY p.honours_retry_at IS NULL ORDER BY p.honours_retry_at,
                                      p.honours_checked_at NULLS FIRST, x.minutes DESC NULLS LAST, p.id)), p.id LIMIT %s""",
        (now, messi, now, now - PERIOD, messi, now - timedelta(days=1), messi, limit),
    ).fetchall()
    out = []
    for player, name in rows:
        observations = [
            {"team": team, "date": str(day)}
            for team, day in conn.execute(
                """SELECT t.name, max(m.match_date) FROM core.player_match_stats s
                   JOIN core.matches m ON m.id = s.match_id AND m.season_id = s.season_id
                   JOIN core.teams t ON t.id = s.team_id
                   WHERE s.player_id = %s AND s.minutes_played > 0 AND m.match_date IS NOT NULL GROUP BY t.name""",
                (player,),
            ).fetchall()
        ]
        out.append((player, name, observations))
    return out


def _complete(body):
    if not isinstance(body, dict) or not QID.fullmatch(str(body.get("identitySourceUrl") or "")):
        return False
    rows = body.get("honours")
    if not isinstance(rows, list) or not rows:
        return False
    for row in rows:
        if not isinstance(row, dict) or row.get("category") not in ("team", "individual"):
            return False
        for field in ("name", "team") if row["category"] == "team" else ("name",):
            if not isinstance(row.get(field), str) or not row[field].strip():
                return False
        seasons = row.get("seasons")
        if not isinstance(seasons, list) or not seasons or any(not isinstance(s, str) or not s.strip() for s in seasons):
            return False
    return True


def save(conn, player, body, now):
    qid = QID.fullmatch(body["identitySourceUrl"]).group(1)
    if not _claim_verified_id(conn, "player", player, qid):
        return False
    conn.execute("DELETE FROM core.player_honour_titles WHERE player_id=%s", (player,))
    for seq, row in enumerate(body["honours"]):
        conn.execute(
            "INSERT INTO core.player_honour_titles(player_id, seq, category, name, team, seasons) VALUES (%s,%s,%s,%s,%s,%s)",
            (player, seq, row["category"], row["name"], row.get("team") if row["category"] == "team" else None, list(row["seasons"])),
        )
    conn.execute(
        """UPDATE core.players SET honours_source_url=%s, honours_revision=%s, honours_fetched_at=%s, honours_checked_at=%s, honours_retry_at=NULL, updated_at=now()
           WHERE id=%s""",
        (body.get("sourceUrl"), body.get("revision"), body.get("fetchedAt") or now, now, player),
    )
    return True


def prepare(conn, get, scope, now):
    """Read outside transactions. None is a completed search with no unique answer, FAILED needs a retry."""
    if scope != "players":
        raise ValueError(scope)
    read = []
    for player, name, observations in candidates(conn, now, BATCH):
        try:
            read.append((player, collect(name, observations)))
        except Exception:  # the collector's network or parsing error: retried on a later run
            read.append((player, FAILED))
    return read


def run(conn, get, scope, now, prepared=None):
    written = unresolved = failed = 0
    for player, body in prepared if prepared is not None else prepare(conn, get, scope, now):
        with conn.transaction():
            if body is not None and not _complete(body):
                failed += 1
                conn.execute("UPDATE core.players SET honours_retry_at=%s WHERE id=%s", (now + RETRY, player))
            elif body and save(conn, player, body, now):
                written += 1
            else:
                unresolved += 1
                conn.execute("UPDATE core.players SET honours_checked_at=%s, honours_retry_at=NULL WHERE id=%s", (now, player))
    if failed:
        return written, unresolved, SourceError("HONOURS_FAILED")
    return written, unresolved
