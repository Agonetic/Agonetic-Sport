"""The rows every player list reads, kept in the base's memory (docs/audits/2026-12-30/FAILURE_MODES_LIST_ROWS.md).

A list of players sorts a whole season, some thousand pages of agg.player_list_editions and its two neighbours, then names the
players it shows. Hours without a visitor and the night's calculations push those pages out of a base that holds 57 GB of data in
4 GB of memory: the first list opened after that waited 1 to 3 s, most of it for the disk, where the next one took 0.2 to 1.5 s.
Every five minutes the calculator reads them once and keeps nothing: PostgreSQL then has them at hand.

It writes nothing and answers nobody: a pass that fails leaves the lists as fast as the disk is.
"""
import time

from .forecast import LEAGUE_PHASE_CUPS
from .models import EUROPE_LEAGUES

# One statement on rows already in memory takes some 20 ms. On a disk busier than this, the pass gives up until the next.
TIMEOUT_MS = 10_000
# A pass this long found much of it on the disk: a visitor would have waited for it. Said in the log.
SLOW_MS = 2_000
# The seasons visitors list: the one being played and the one before it.
SEASONS = 2
# The competitions a list holds when nobody chose one, whose players are named with their photo.
MAIN = [*EUROPE_LEAGUES, *LEAGUE_PHASE_CUPS]

# What a list sorts and filters on: the rows, and the indexes that answer a list without them (215, 218). No index holds a row's
# own address (ctid), so counting it reads the rows; each ORDER BY is the order of one index, walked alone.
SEASON = (
    "SELECT count(ctid) FROM agg.player_list_editions WHERE season_id = %(season)s",
    "SELECT count(ctid) FROM agg.player_list_teams WHERE season_id = %(season)s",
    "SELECT count(ctid) FROM agg.player_list_positions WHERE season_id = %(season)s",
    "SELECT count(ctid) FROM agg.player_level WHERE season_id = %(season)s",
    "SELECT count(ctid) FROM agg.player_power WHERE season_id = %(season)s",
    """SELECT sum(r.starts) FROM (SELECT starts FROM agg.player_list_editions WHERE season_id = %(season)s
         ORDER BY season_id, competition_season_id, player_id OFFSET 0) r""",
    """SELECT sum(r.first_order) FROM (SELECT first_order FROM agg.player_list_teams WHERE season_id = %(season)s
         ORDER BY season_id, player_id, competition_season_id OFFSET 0) r""",
    """SELECT sum(r.minutes) FROM (SELECT minutes FROM agg.player_list_positions WHERE season_id = %(season)s
         ORDER BY season_id, player_id, competition_season_id OFFSET 0) r""",
    """SELECT sum(r.minutes) FROM (SELECT minutes FROM agg.player_list_positions WHERE season_id = %(season)s
         ORDER BY season_id, competition_season_id, player_id OFFSET 0) r""",
    """SELECT sum(r.score) FROM (SELECT score FROM agg.player_level WHERE season_id = %(season)s ORDER BY season_id, player_id OFFSET 0) r""",
)
# What it shows of each player: the name, the public id, the photo. The id is looked for among all those of the player, or in the
# index of the current ones: the planner takes either (api.player_keys).
PLAYERS = """
WITH main AS (
  SELECT DISTINCT r.player_id FROM agg.player_list_editions r
  WHERE r.season_id = %(season)s AND r.competition_season_id = ANY(ARRAY(
    SELECT cs.id FROM core.competition_seasons cs JOIN core.provider_ids k
      ON k.entity_type = 'competition' AND k.provider = 'pitchapi' AND k.is_current AND k.entity_id = cs.competition_id
    WHERE cs.season_id = %(season)s AND k.provider_key = ANY(%(main)s))))
SELECT count(p.ctid), count(a.ctid), count(k.ctid), count(c.provider_key)
FROM main JOIN core.players p ON p.id = main.player_id
LEFT JOIN core.assets a ON a.id = p.photo_asset_id
LEFT JOIN core.provider_ids k ON k.entity_type = 'player' AND k.entity_id = p.id
LEFT JOIN core.provider_ids c ON c.entity_type = 'player' AND c.provider = 'pitchapi' AND c.is_current AND c.entity_id = p.id"""


def seasons(conn):
    """The latest seasons that have a list, the latest first."""
    found, below = [], 32767
    while len(found) < SEASONS:
        below = conn.execute("SELECT max(season_id) FROM agg.player_list_editions WHERE season_id < %s", (below,)).fetchone()[0]
        if below is None:
            break
        found.append(below)
    return found


def read(conn, *, clock=time.monotonic):
    """One pass: how many milliseconds it took."""
    started = clock()
    for season in seasons(conn):
        for statement in (*SEASON, PLAYERS):
            # One short transaction each: a pass holds no snapshot longer than a list does. By index: a table read in order goes
            # through a small ring of pages that PostgreSQL reuses at once. Player by player: a merge would walk every player held.
            with conn.transaction():
                conn.execute(f"SET LOCAL statement_timeout = {TIMEOUT_MS}")
                conn.execute("SET LOCAL enable_seqscan = off")
                conn.execute("SET LOCAL enable_mergejoin = off")
                conn.execute("SET LOCAL enable_hashjoin = off")
                conn.execute(statement, {"season": season, "main": MAIN})
    took = round((clock() - started) * 1000)
    if took >= SLOW_MS:
        print(f"list rows read from the disk ms={took}", flush=True)
    return took
