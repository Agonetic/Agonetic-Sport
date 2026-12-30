"""The players' pages of the season in progress, kept ready (migration 316, docs/audits/2026-12-30/FAILURE_MODES_PLAYER_PAGE.md).

A player's page reads eight to ten addresses. The calculator asks the read API for the whole of it once (GET /api/ops/player-pages/{id},
behind the status page's key) and writes the answer beside its marks: what the page was made from, in one line
(agg.player_page_marks). A visitor then costs one light statement. As for the matches (match_pages.py), the API reads and this
only writes, so a kept page is the live answer.

The API gives a page only while its player's marks are those it was made with, to the row: a page that is due is never an old one,
it is one read live again. The night's levels move the marks of everyone, a match those of who played it.

Kept: the best ranked players of the ten main competitions. Off without V2_READ_API_ORIGIN and V2_OPS_KEY (worker.yaml).
A failure leaves the rows as they are.
"""
import gzip
import time
from datetime import datetime, timezone
from urllib.parse import quote

from .home_snapshots import settings
from .list_rows import MAIN
from .planner import current_season
from .sources import SourceError
from .sources.http import json_getter

# One page a pass at most, this long after the one before: some 40 % of one processor while they are all made (the night's levels, a
# Deploy that changes their shape), nothing once they are.
NEXT_SECONDS = 2
# How many: each one costs the read API some 0.8 s a night, visited or not (3,000: forty minutes). The others' pages are read as before.
KEPT = 3000
# The marks compared in one statement (half a millisecond each). While pages are made, the best ranked are compared again each time:
# the night's levels move everyone's in the middle of a turn.
CHUNK = FIRST = 300
# Between two turns of all the players where nothing was due: a match's players are ready again within some minutes.
TURN_SECONDS = 300
# How many wait their turn at most: the best ranked are looked at again after two minutes, while a match day moves many pages.
QUEUE = 60
# The players are listed again this often, by rank, and the first one is asked whatever his marks say: only an answer tells that the
# API's shape is another (a Deploy).
LIST_SECONDS = 3600
# A page is made again within a day whatever its marks say: a club's name or crest in his matches is in none of them. The API gives
# none older than two days (KEPT_MAX_HOURS of player-page.mjs).
RENEW = "24 hours"
# A player whose page cannot be kept now is left aside this long; one whose question failed, this long.
ASIDE_SECONDS, FAILED_SECONDS = 3600, 600
# After a failure, nothing is asked for this long, then twice as long: each one counts in the alarm on the API's 5xx.
PAUSE_SECONDS, MAX_PAUSE_SECONDS = 120, 1800
TIMEOUT_SECONDS = 15
# One page is 1 MiB at most (player-page.mjs), written as JSON in JSON.
MAX_BYTES = 3 * 1024 * 1024

# The players a page is kept for, the best ranked first, then those with no rank.
KEPT_PLAYERS = f"""
SELECT r.player_id FROM agg.player_list_editions r
JOIN core.players p ON p.id = r.player_id AND p.merged_into IS NULL
LEFT JOIN agg.player_level l ON l.season_id = r.season_id AND l.player_id = r.player_id
WHERE r.season_id = %(season)s AND r.competition_season_id = ANY(ARRAY(
  SELECT cs.id FROM core.competition_seasons cs JOIN core.provider_ids k
    ON k.entity_type = 'competition' AND k.provider = 'pitchapi' AND k.is_current AND k.entity_id = cs.competition_id
  WHERE cs.season_id = %(season)s AND k.provider_key = ANY(%(main)s)))
GROUP BY r.player_id ORDER BY max(l.score) DESC NULLS LAST, r.player_id LIMIT {KEPT}"""

# Those of `ids` whose page is missing, of another shape, too old, or made from what has moved since; in the order given.
DUE = f"""
SELECT x.id FROM unnest(%(ids)s::integer[]) WITH ORDINALITY x(id, n)
JOIN agg.player_page_marks k ON k.player_id = x.id AND k.season_id = %(season)s
LEFT JOIN agg.player_pages p ON p.season_id = %(season)s AND p.player_id = x.id
WHERE p.player_id IS NULL OR p.form <> %(form)s OR p.read_at < now() - interval '{RENEW}' OR p.id <> k.id OR p.marks <> k.marks
ORDER BY x.n"""


def players(conn, season):
    return [row[0] for row in conn.execute(KEPT_PLAYERS, {"season": season, "main": MAIN}).fetchall()]


def due(conn, season, form, ids):
    return [row[0] for row in conn.execute(DUE, {"season": season, "form": form, "ids": list(ids)}).fetchall()] if ids else []


def mark(conn, season, ident):
    """(his public id, his marks), or None: merged since, or removed."""
    return conn.execute("SELECT id, marks FROM agg.player_page_marks WHERE season_id = %s AND player_id = %s", (season, ident)).fetchone()


def prune(conn, season, ids):
    """The pages of the other seasons, and of the players no longer kept."""
    return conn.execute("DELETE FROM agg.player_pages WHERE season_id <> %s OR NOT player_id = ANY(%s)", (season, list(ids))).rowcount


def write(conn, season, ident, marked, answer):
    """One answer of the API, under the marks read before it was asked: what changed meanwhile makes it due again. True when a
    row was written. Never back in time, by the API's clock: two workers may cross (a Deploy)."""
    key, marks = marked
    row = {
        "ident": ident, "season": season, "key": key, "marks": marks, "form": answer["form"], "at": answer["at"],
        "digest": answer["digest"], "body": gzip.compress(answer["body"].encode(), 6, mtime=0),
    }
    with conn.transaction():
        # A public id that names another player since.
        conn.execute("DELETE FROM agg.player_pages WHERE id = %(key)s AND season_id = %(season)s AND player_id <> %(ident)s", row)
        return conn.execute(
            """INSERT INTO agg.player_pages AS h (player_id, season_id, id, form, marks, digest, read_at, body)
               VALUES (%(ident)s, %(season)s, %(key)s, %(form)s, %(marks)s, %(digest)s, %(at)s, %(body)s)
               ON CONFLICT (season_id, player_id) DO UPDATE
                 SET id = EXCLUDED.id, form = EXCLUDED.form, marks = EXCLUDED.marks, digest = EXCLUDED.digest, read_at = EXCLUDED.read_at,
                   body = CASE WHEN h.digest = EXCLUDED.digest THEN h.body ELSE EXCLUDED.body END
                 WHERE h.read_at < EXCLUDED.read_at AND (h.digest, h.read_at) IS DISTINCT FROM (EXCLUDED.digest, EXCLUDED.read_at)""",
            row,
        ).rowcount > 0


def keeper():
    """What the calculator holds: off, a keeper that nothing is ever due for."""
    known = settings()
    held = Keeper(json_getter(interval=0, retries=0, timeout=TIMEOUT_SECONDS), *(known or (None, None)))
    held.next = held.next if known else float("inf")
    return held


class Keeper:
    """Whose page is next, and when."""

    def __init__(self, get, origin, key, *, clock=time.monotonic, today=lambda: datetime.now(timezone.utc)):
        self.get, self.origin, self.key, self.clock, self.today = get, origin, key, clock, today
        self.next = float("-inf")
        self.season = None
        self.order, self.listed = [], float("-inf")  # the players, and when they were listed
        self.at = 0  # how far the turn is
        self.queue, self.asked = [], False  # who is next, and whether anyone was since the last look
        self.aside = {}  # player: until when
        self.failures = 0
        self.form = None  # the API's shape, as its last answer said it
        self.answered = False  # whether the API ever answered: before a Deploy reaches it, it knows no such address

    def step(self, conn):
        """The next page when one is due: "written", "aside" (it cannot be kept now), or None when nothing was. An error is raised
        once the next pass is planned."""
        now = self.clock()
        if now < self.next:
            return None
        self.next = now + NEXT_SECONDS
        if not self.queue:
            self._look(conn, now)
        if not self.queue:
            return None
        ident, self.asked = self.queue.pop(0), True
        marked = mark(conn, self.season, ident)
        if marked is None:
            return None
        # No transaction is open while the API answers.
        url = f"{self.origin}/api/ops/player-pages/{marked[0]}?season={quote(label(self.season), safe='')}"
        try:
            answer = self.get(url, headers={"X-Vega-Ops-Key": self.key}, max_bytes=MAX_BYTES)
        except SourceError as error:
            if error.code == "HTTP_404" and self.answered:
                self.aside[ident] = now + ASIDE_SECONDS
                return "aside"  # the API does not know him: nothing is wrong with it
            self.aside[ident] = now + FAILED_SECONDS
            self.failures += 1
            self.next = self.clock() + min(PAUSE_SECONDS * 2 ** (self.failures - 1), MAX_PAUSE_SECONDS)
            raise
        self.failures, self.answered = 0, True
        if self.form != answer["form"]:
            # The pages of another shape are due, from the first.
            self.form, self.queue, self.at = answer["form"], [], 0
        if answer.get("body") is None:
            self.aside[ident] = now + ASIDE_SECONDS
            return "aside"
        try:
            write(conn, self.season, ident, marked, answer)
        except Exception:
            self.aside[ident] = now + FAILED_SECONDS
            raise
        return "written"

    def _look(self, conn, now):
        """The next players whose page is due: among the best ranked, then in the turn of all of them."""
        season = current_season(self.today())
        if now - self.listed >= LIST_SECONDS:
            # In July, the site stays on the season before until a competition of the new one has started (defaultSeason).
            order = players(conn, season)
            if not order:
                season, order = season - 1, players(conn, season - 1)
            if season != self.season:
                self.season, self.at = season, 0
            self.order, self.listed, self.form = order, now, None
        self.aside = {ident: until for ident, until in self.aside.items() if until > now}
        if self.form is None:
            self.queue = [ident for ident in self.order[:FIRST] if ident not in self.aside][:1]
            return
        turn = self.order[self.at:self.at + CHUNK]
        ids = [ident for ident in dict.fromkeys((self.order[:FIRST] if self.asked else []) + turn) if ident not in self.aside]
        found = due(conn, self.season, self.form, ids)
        self.asked, self.queue = False, found[:QUEUE]
        if len(found) > QUEUE:
            return
        self.at += CHUNK
        if self.at >= len(self.order):
            self.at = 0
            if self.order:
                prune(conn, self.season, self.order)
            if not self.queue:
                self.next = now + TURN_SECONDS


def label(season):
    return f"{season}/{season + 1}"
