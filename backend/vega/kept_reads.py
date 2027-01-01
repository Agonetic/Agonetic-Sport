"""The reads a crowd asks the most of the base for, kept ready (migration 372, docs/audits/2027-01-01/FAILURE_MODES_KEPT_READS.md).

A club's page opens with its season, 0.15 s of the base, and a player's page ranks him among the players of his position in the clubs
of his club's level, 0.1 s: a hundred clubs and two hundred such lists opened in ten seconds are more than the base can do. The
calculator asks the read API what there is to keep (GET /api/ops/kept-reads, behind the status page's key), then each answer
(GET /api/ops/kept-reads/{key}), and writes it. As for the players (player_pages.py), the API reads and this only writes.

Every half a minute the clubs' seasons are compared with what they are made from: one that moved is read again first. A list is
read again on time alone. Off without V2_READ_API_ORIGIN and V2_OPS_KEY (worker.yaml). A failure leaves the rows as they are.
"""
import gzip
import time
from datetime import datetime, timezone
from urllib.parse import quote

from . import player_pages
from .home_snapshots import settings
from .planner import current_season
from .sources import SourceError
from .sources.http import json_getter

# One answer a pass at most, this long after the one before: some 5 % of one processor while they are all read.
NEXT_SECONDS = 2
# What there is to keep is asked this often: the night's levels change who is compared with whom.
LIST_SECONDS = 600
# The clubs are compared this often, all at once: a goal or a whistle is in a club's season a minute later.
COMPARE_SECONDS = 30
# A club's season is read again after this long whatever its marks say (an opponent's crest is in none), and a list, whose ranks move a
# little with every match. The API gives neither for more than a day, and half a day (KINDS of kept-reads.mjs).
RENEW = {"club": "6 hours", "peers": "3 hours"}
# An answer that cannot be kept now is left aside this long.
ASIDE_SECONDS = 1800
PAUSE_SECONDS, MAX_PAUSE_SECONDS = 120, 1800
TIMEOUT_SECONDS = 15
# One answer is 2 MiB at most (kept-reads.mjs), written as JSON in JSON.
MAX_BYTES = 6 * 1024 * 1024

# A club by the id the site gives it, as api.internal_id, which this role may not call: the provider's, or its own row's; the row it was
# merged into.
MARKS = r"""
SELECT x.key, k.marks FROM unnest(%(keys)s::text[], %(clubs)s::text[]) x(key, club)
CROSS JOIN LATERAL (SELECT coalesce(c.merged_into, c.id) AS id FROM core.teams c WHERE c.id = coalesce(
  (SELECT p.entity_id FROM core.provider_ids p WHERE p.entity_type = 'team' AND p.provider = 'pitchapi' AND p.provider_key = x.club
   ORDER BY p.is_current DESC LIMIT 1),
  CASE WHEN x.club ~ '^t_v\d{7}$' THEN substr(x.club, 4)::integer END) OFFSET 0) t
JOIN agg.club_season_marks k ON k.team_id = t.id AND k.season_id = %(season)s"""

# Since when a club's answer may be wrong: the last time it was known to be right, not when it is seen to have moved. After a stop of the
# comparisons, an old answer is not given again. One of a club no longer listed, or that no row answers for, has moved too.
COMPARE = f"""
WITH now_marks AS MATERIALIZED ({MARKS}),
moved AS (UPDATE agg.kept_reads r SET moved_at = greatest(r.read_at, (SELECT k.began_at FROM agg.kept_turns k WHERE k.kind = 'club'))
  WHERE r.kind = 'club' AND r.moved_at IS NULL AND NOT EXISTS (SELECT FROM now_marks n WHERE n.key = r.key AND n.marks = r.marks) RETURNING r.key)
INSERT INTO agg.kept_turns AS t (kind, began_at) SELECT 'club', now() FROM (SELECT count(*) FROM moved) done
ON CONFLICT (kind) DO UPDATE SET began_at = EXCLUDED.began_at WHERE t.began_at < EXCLUDED.began_at AND t.began_at IS DISTINCT FROM EXCLUDED.began_at"""

# Those of `keys` with no answer, one of another shape, one that moved or one read too long ago: what moved first, the oldest
# before (a club that scores twice takes no other's turn), then the order given.
DUE = f"""
SELECT x.key FROM unnest(%(keys)s::text[]) WITH ORDINALITY x(key, n) LEFT JOIN agg.kept_reads r ON r.key = x.key
WHERE r.key IS NULL OR r.form <> %(form)s OR r.moved_at IS NOT NULL
  OR r.read_at < now() - CASE r.kind WHEN 'club' THEN interval '{RENEW["club"]}' ELSE interval '{RENEW["peers"]}' END
ORDER BY r.moved_at NULLS LAST, r.key IS NOT NULL, x.n"""


def clubs_of(reads):
    return [(read["key"], read["club"]) for read in reads if read["kind"] == "club"]


def compare(conn, season, reads):
    """Writes down which clubs' seasons moved since they were read, and that all were compared now."""
    clubs = clubs_of(reads)
    conn.execute(COMPARE, {"keys": [key for key, _ in clubs], "clubs": [club for _, club in clubs], "season": season})


def due(conn, form, keys):
    return [row[0] for row in conn.execute(DUE, {"keys": list(keys), "form": form}).fetchall()] if keys else []


def mark(conn, season, read):
    """What a club's season is made from now; nothing for a list."""
    if read["kind"] != "club":
        return ""
    row = conn.execute(MARKS, {"keys": [read["key"]], "clubs": [read["club"]], "season": season}).fetchone()
    return row[1] if row else None


def ready(conn, season):
    """What a visitor finds ready now, in one line for the log: without it, a base that nothing is kept in says nothing."""
    clubs, lists, players = conn.execute(
        """SELECT count(*) FILTER (WHERE kind = 'club' AND moved_at IS NULL), count(*) FILTER (WHERE kind = 'peers'),
             (SELECT count(*) FROM agg.player_pages p WHERE p.season_id = %(season)s AND NOT EXISTS
               (SELECT FROM agg.player_pages_moved m WHERE m.season_id = p.season_id AND m.player_id = p.player_id))
           FROM agg.kept_reads""",
        {"season": season},
    ).fetchone()
    return f"clubs={clubs} lists={lists} players={players}"


def prune(conn, keys):
    """The answers nobody asks for any more: the site may hold yesterday's levels for some time."""
    return conn.execute("DELETE FROM agg.kept_reads WHERE NOT key = ANY(%s) AND read_at < now() - interval '1 day'", (list(keys),)).rowcount


def write(conn, marks, answer):
    """One answer of the API, under the marks read before it was asked: what changed meanwhile makes it due again. True when a
    row was written. Never back in time, by the API's clock: two workers may cross (a Deploy)."""
    row = {**{name: answer[name] for name in ("key", "kind", "form", "at", "digest")}, "marks": marks, "body": gzip.compress(answer["body"].encode(), 6, mtime=0)}
    return conn.execute(
        """INSERT INTO agg.kept_reads AS h (key, kind, form, marks, digest, read_at, body)
           VALUES (%(key)s, %(kind)s, %(form)s, %(marks)s, %(digest)s, %(at)s, %(body)s)
           ON CONFLICT (key) DO UPDATE
             SET form = EXCLUDED.form, marks = EXCLUDED.marks, digest = EXCLUDED.digest, read_at = EXCLUDED.read_at, moved_at = NULL,
               body = CASE WHEN h.digest = EXCLUDED.digest THEN h.body ELSE EXCLUDED.body END
             WHERE h.read_at < EXCLUDED.read_at AND (h.digest, h.read_at) IS DISTINCT FROM (EXCLUDED.digest, EXCLUDED.read_at)""",
        row,
    ).rowcount > 0


def keeper():
    """What the calculator holds: off, a keeper that nothing is ever due for."""
    known = settings()
    held = Keeper(json_getter(interval=0, retries=0, timeout=TIMEOUT_SECONDS), *(known or (None, None)))
    held.off = not known
    return held


class Keeper:
    """Which answer is next, and when."""

    def __init__(self, get, origin, key, *, clock=time.monotonic, today=lambda: datetime.now(timezone.utc)):
        self.get, self.origin, self.key, self.clock, self.today = get, origin, key, clock, today
        self.off = False
        self.next = self.listed = self.compared = float("-inf")
        self.season, self.form, self.reads = None, None, {}  # what there is to keep, by key
        self.queue, self.aside = [], {}  # who is next; key: until when
        self.failures = 0

    def step(self, conn):
        """The next answer when one is due: "written", "aside" (it cannot be kept now), "listed" once what there is to keep was asked, or None
        when nothing was due. An error is raised once the next pass is planned."""
        now = self.clock()
        if self.off:
            return None
        if self.reads and now - self.compared >= COMPARE_SECONDS:
            self.compared = now
            compare(conn, self.season, self.reads.values())
            self.queue = []  # a club that moved comes before the rest
        if now < self.next:
            return None
        self.next = now + NEXT_SECONDS
        if now - self.listed >= LIST_SECONDS:
            self._list(conn, now)
            return "listed"
        if not self.queue:
            self.aside = {key: until for key, until in self.aside.items() if until > now}
            self.queue = [key for key in due(conn, self.form, self.reads) if key not in self.aside]
        if not self.queue:
            return None
        read = self.reads[self.queue.pop(0)]
        marks = mark(conn, self.season, read)
        if marks is None:
            self.aside[read["key"]] = now + ASIDE_SECONDS
            return "aside"
        # No transaction is open while the API answers.
        try:
            answer = self._ask(f"{self.origin}/api/ops/kept-reads/{read['key']}?season={self._season()}")
        except SourceError as error:
            self.aside[read["key"]] = now + ASIDE_SECONDS
            if error.code == "HTTP_404":
                # The levels have moved: the API no longer compares these clubs. Nothing is wrong with it.
                self.failures, self.next, self.listed = 0, now + NEXT_SECONDS, float("-inf")
                return "aside"
            raise
        if answer.get("body") is None:
            self.aside[read["key"]] = now + ASIDE_SECONDS
            return "aside"
        if answer["form"] != self.form:
            self.listed = float("-inf")  # a Deploy reached the API
        try:
            return "written" if write(conn, marks, answer) else None
        except Exception:
            self.aside[read["key"]] = now + ASIDE_SECONDS  # one the base refuses takes no turn of the others
            raise

    def _season(self):
        return quote(player_pages.label(self.season), safe="")

    def _ask(self, url):
        try:
            answer = self.get(url, headers={"X-Vega-Ops-Key": self.key}, max_bytes=MAX_BYTES)
        except SourceError:
            self.failures += 1
            self.next = self.clock() + min(PAUSE_SECONDS * 2 ** (self.failures - 1), MAX_PAUSE_SECONDS)
            raise
        self.failures = 0
        return answer

    def _list(self, conn, now):
        """What there is to keep now. In July, the site stays on the season before until a competition of the new one has started."""
        self.listed = now - LIST_SECONDS + player_pages.RETRY_SECONDS
        season = current_season(self.today())
        if not player_pages.players(conn, season):
            season -= 1
        self.season = season
        answer = self._ask(f"{self.origin}/api/ops/kept-reads?season={self._season()}")
        self.listed, self.form, self.queue = now, answer["form"], []
        self.reads = {read["key"]: read for read in answer["reads"]}
        if self.reads:
            prune(conn, self.reads)
