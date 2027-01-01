"""The finished matches' pages, kept ready (migration 302, docs/audits/2026-12-29/FAILURE_MODES_MATCH_PAGE.md, sections C to E).

A finished match's page reads thirteen addresses. When its data arrive or change, the calculator asks the read API for the
whole of it once (GET /api/ops/match-pages/{id}, behind the status page's key) and writes the answer: a visitor then costs one
light statement. As for the homes (home_snapshots.py), the API reads and this only writes, so a kept page is the live answer.

What is due, the latest match first: a match with no page, or whose revision or version moved; one whose names, photos, grades,
own xG or videos moved (STAMPS, a turn of all the pages in about half an hour); one read too long ago (RENEW). The API serves a
page only while its match's revision and version are those it was read at, and reads every other live.

Off without V2_READ_API_ORIGIN and V2_OPS_KEY (worker.yaml). A failure leaves the rows as they are.
"""
import gzip
import time

from .home_snapshots import settings
from .sources import SourceError
from .sources.http import json_getter

# The matches kept: those of the last two years, the season under way and the one before.
WINDOW = "2 years"
# One page a pass at most, this long after the one before: about a fifth of one processor while they are all made (a Deploy
# that changes their shape), nothing once they are.
NEXT_SECONDS = 2
# What is due is looked up this often, so that a match just finished comes before the rest of a long queue.
LOOK_SECONDS = 60
DUE = 40
# The pages whose stamp is read again at each look, the matches of the last three days besides.
STAMPED = 400
RECENT = "3 days"
# What no mark tells (an absence learnt later, a stadium's name): a page is read again after a quarter of its match's age, six
# hours at least and thirty days at most (KEPT_MAX_DAYS of match-page.mjs is beyond).
RENEW = "least(greatest((now() - m.kickoff_at) / 4, interval '6 hours'), interval '30 days')"
# A match the API could not give, or whose data are still arriving, is left aside this long, then twice as long at each time;
# until then when its revision or its version moves.
ASIDE_SECONDS, MAX_ASIDE_SECONDS = 600, 6 * 3600
# With nothing due, one page is asked again this often: only an answer tells that the API's shape is another (a Deploy).
PROBE_SECONDS = 600
# After a failure, nothing is asked for this long, then twice as long: each one counts in the alarm on the API's 5xx.
PAUSE_SECONDS, MAX_PAUSE_SECONDS = 120, 1800
TIMEOUT_SECONDS = 15
# One page is 2 MiB at most (match-page.mjs), written as JSON in JSON.
MAX_BYTES = 6 * 1024 * 1024

# The matches a page is kept for: those the site opens as finished, with a detail (api.match_detail_fixtures, 200).
MATCHES_WITH_DETAILS = """
  FROM core.matches m
  JOIN core.competition_seasons cs ON cs.id = m.competition_season_id AND cs.archive_key IS NULL
  JOIN core.match_coverage mc ON mc.season_id = m.season_id AND mc.match_id = m.id
    AND 'ok' IN (mc.player_stats::text, mc.team_stats::text, mc.events::text, mc.shots::text, mc.lineups::text)
  LEFT JOIN ops.resource_versions v ON v.resource_kind = 'match' AND v.resource_id = m.id"""
IN_WINDOW = f"m.status = 'finished' AND m.kickoff_at BETWEEN now() - interval '{WINDOW}' AND now()"
KEPT_MATCHES = f"""{MATCHES_WITH_DETAILS}
  LEFT JOIN agg.match_pages p ON p.match_id = m.id
  WHERE {IN_WINDOW}"""

DUE_SQL = f"""SELECT m.id {KEPT_MATCHES}
    AND NOT m.id = ANY(%(aside)s)
    AND (p.match_id IS NULL OR p.form <> %(form)s OR p.revision <> m.revision OR p.version <> coalesce(v.version, 0) OR p.read_at < now() - {RENEW})
  ORDER BY m.kickoff_at DESC, m.id DESC LIMIT %(limit)s"""

# Track both displayed precisions (one decimal on 100 and on 10), visibility and ties.
# The page adds shot probabilities before rounding, so its inputs must keep their precision.
STAMPS = f"""
SELECT m.id, coalesce(k.provider_key, 'm_v' || lpad(m.id::text, 7, '0')) AS key, m.revision, coalesce(v.version, 0) AS version,
  md5(concat_ws('|', h.name, h.crest_asset_id, a.name, a.crest_asset_id, c.name, c.logo_asset_id, r.name,
    (SELECT string_agg(concat_ws(':', player_id, team_id, role, minutes, round(grade, 1), round(grade), shown,
                                  shown AND previous = score,
                                  -- rankings.mjs compares with the first in the tie, not simply the previous player.
                                  CASE WHEN shown AND previous <> score AND previous - score <= 1e-9
                                       THEN previous::text || ':' || score::text END), ',' ORDER BY score DESC, player_id)
       FROM (
         SELECT *, lag(score) OVER (PARTITION BY shown ORDER BY score DESC, player_id) AS previous
           FROM (
             SELECT g.player_id, g.team_id, g.role, g.minutes, g.z::numeric::float8 AS score,
                    g.minutes >= 20 OR abs(g.z::numeric::float8) >= 1 AS shown,
                    (100 / (1 + power(10, -g.z / 4.0)))::numeric AS grade
               FROM agg.player_match_grades g WHERE g.season_id = m.season_id AND g.match_id = m.id
           ) scores
       ) ranked),
    (SELECT string_agg(concat_ws(':', x.shot_no, x.xg, x.shot_version), ',' ORDER BY x.shot_no)
       FROM agg.shot_xg x WHERE x.season_id = m.season_id AND x.match_id = m.id),
    (SELECT string_agg(concat_ws(':', w.channel_key, w.platform, w.video_id, w.embeddable,
                         w.territories, w.source <> 'youtube_rss', coalesce(w.region_allowed, '{{}}'), coalesce(w.region_blocked, '{{}}')),
                       ',' ORDER BY w.channel_key, w.platform, w.video_id)
       FROM core.match_highlights w WHERE w.match_id = m.id),
    (SELECT string_agg(concat_ws(':', i.id, i.name, i.photo_asset_id), ',' ORDER BY i.id)
       FROM (
         SELECT l.player_id FROM core.lineup_players l WHERE l.season_id = m.season_id AND l.match_id = m.id
         UNION
         SELECT s.player_id FROM core.player_match_stats s WHERE s.season_id = m.season_id AND s.match_id = m.id
       ) players JOIN core.players i ON i.id = players.player_id)
  )) AS stamp
{MATCHES_WITH_DETAILS}
JOIN core.competitions c ON c.id = cs.competition_id
LEFT JOIN core.rounds r ON r.id = m.round_id
LEFT JOIN core.teams ht ON ht.id = m.home_team_id
LEFT JOIN core.teams h ON h.id = coalesce(ht.merged_into, ht.id)
LEFT JOIN core.teams awt ON awt.id = m.away_team_id
LEFT JOIN core.teams a ON a.id = coalesce(awt.merged_into, awt.id)
LEFT JOIN core.provider_ids k ON k.entity_type = 'match' AND k.entity_id = m.id AND k.provider = 'pitchapi' AND k.is_current
WHERE m.id = ANY(%(ids)s) AND {IN_WINDOW}"""


def stamps(conn, ids):
    """{match: (its public id, revision, version, stamp)}."""
    return {row[0]: tuple(row[1:]) for row in conn.execute(STAMPS, {"ids": list(ids)}).fetchall()} if ids else {}


def due(conn, form, aside=(), limit=DUE):
    """The matches whose page is missing, no longer its match's, or read too long ago: the latest first."""
    return [row[0] for row in conn.execute(DUE_SQL, {"form": form, "aside": list(aside), "limit": limit}).fetchall()]


def moved(conn, after=0, limit=STAMPED):
    """The kept pages whose stamp moved, among the last days' and the `limit` next ones past `after`; and where to go on."""
    turn = conn.execute("SELECT match_id, stamp FROM agg.match_pages WHERE match_id > %s ORDER BY match_id LIMIT %s", (after, limit)).fetchall()
    held = dict(conn.execute(f"""SELECT p.match_id, p.stamp FROM agg.match_pages p JOIN core.matches m ON m.id = p.match_id
                                 WHERE m.status = 'finished' AND m.kickoff_at > now() - interval '{RECENT}'""").fetchall())
    held.update(turn)
    now = stamps(conn, sorted(held))
    changed = [ident for ident, stamp in held.items() if ident in now and now[ident][3] != stamp]
    return sorted(changed, reverse=True), (turn[-1][0] if len(turn) == limit else 0)


def prune(conn):
    """The pages of the matches that are no longer kept: too old, removed, or not finished after all."""
    return conn.execute(f"DELETE FROM agg.match_pages d WHERE NOT EXISTS (SELECT 1 {KEPT_MATCHES} AND m.id = d.match_id)").rowcount


def write(conn, ident, mark, answer):
    """One answer of the API, under the match's marks read before it was asked: what changed meanwhile makes it due again.
    True when a row was written. Never back in time, by the API's clock: two workers may cross (a Deploy)."""
    key, revision, version, stamp = mark
    row = {
        "ident": ident, "key": key, "revision": revision, "version": version, "stamp": stamp, "form": answer["form"], "at": answer["at"],
        "digest": answer["digest"], "body": gzip.compress(answer["body"].encode(), 6, mtime=0),
    }
    with conn.transaction():
        # A public id that names another match since.
        conn.execute("DELETE FROM agg.match_pages WHERE id = %(key)s AND match_id <> %(ident)s", row)
        return conn.execute(
            """INSERT INTO agg.match_pages AS h (match_id, id, form, revision, version, stamp, digest, read_at, body)
               VALUES (%(ident)s, %(key)s, %(form)s, %(revision)s, %(version)s, %(stamp)s, %(digest)s, %(at)s, %(body)s)
               ON CONFLICT (match_id) DO UPDATE
                 SET id = EXCLUDED.id, form = EXCLUDED.form, revision = EXCLUDED.revision, version = EXCLUDED.version, stamp = EXCLUDED.stamp,
                   digest = EXCLUDED.digest, read_at = EXCLUDED.read_at, body = CASE WHEN h.digest = EXCLUDED.digest THEN h.body ELSE EXCLUDED.body END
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
    """Which page is next, and when."""

    def __init__(self, get, origin, key, *, clock=time.monotonic):
        self.get, self.origin, self.key, self.clock = get, origin, key, clock
        self.next = self.look = float("-inf")
        self.queue, self.changed = [], []
        self.aside = {}  # match: (until when, its marks then, how many times)
        self.after = 0  # the last match of the turn of stamps
        self.failures = 0
        self.form, self.told = None, float("-inf")  # the API's shape, and when it last said it

    def step(self, conn):
        """The next page when one is due: "written", "waiting" (its data are still arriving), or None when nothing was. An
        error is raised once the next pass is planned."""
        now = self.clock()
        if now < self.next:
            return None
        self.next = now + NEXT_SECONDS
        if now >= self.look:
            self._look(conn, now)
        if not self.queue:
            self.next = self.look
            return None
        ident = self.queue.pop(0)
        if ident in self.changed:
            self.changed.remove(ident)
        mark = stamps(conn, [ident]).get(ident)
        if mark is None:
            return None
        # No transaction is open while the API answers.
        try:
            answer = self.get(f"{self.origin}/api/ops/match-pages/{mark[0]}", headers={"X-Vega-Ops-Key": self.key}, max_bytes=MAX_BYTES)
        except SourceError:
            # The API fails, not this match, when the question before failed too: it is not left aside for longer.
            self._leave(ident, mark, now, again=self.failures == 0)
            self.failures += 1
            self.next = self.clock() + min(PAUSE_SECONDS * 2 ** (self.failures - 1), MAX_PAUSE_SECONDS)
            raise
        self.failures, self.told = 0, now
        if self.form != answer["form"]:
            # The pages of another shape are due.
            self.form, self.look = answer["form"], float("-inf")
        if answer.get("body") is None:
            self._leave(ident, mark, now)
            return "waiting"
        try:
            saved = write(conn, ident, mark, answer)
        except Exception:
            self._leave(ident, mark, now)
            raise
        self.aside.pop(ident, None)
        return "written" if saved else None

    def _leave(self, ident, mark, now, *, again=True):
        times = max(self.aside[ident][2] + again, 1) if ident in self.aside else 1
        self.aside[ident] = (now + min(ASIDE_SECONDS * 2 ** (times - 1), MAX_ASIDE_SECONDS), mark, times)

    def _look(self, conn, now):
        self.look = now + LOOK_SECONDS
        # One whose data arrived starts again; one whose time is up keeps its count.
        marks = stamps(conn, sorted(self.aside))
        self.aside = {ident: left for ident, left in self.aside.items() if ident in marks and marks[ident][1:3] == left[1][1:3]}
        waiting = {ident for ident, left in self.aside.items() if left[0] > now}
        changed, after = moved(conn, self.after)
        if after < self.after or not after:
            prune(conn)
        self.after = after
        self.changed = [i for i in dict.fromkeys(self.changed + changed) if i not in waiting]
        last = conn.execute(
            "SELECT match_id, form FROM agg.match_pages WHERE NOT match_id = ANY(%s) ORDER BY read_at DESC LIMIT 1",
            (list(waiting),),
        ).fetchone()
        missing = due(conn, self.form or (last[1] if last else ""), waiting)
        # The matches just played, then what changed, then the rest of those with no page.
        self.queue = list(dict.fromkeys(missing[:DUE // 4] + self.changed[:DUE // 2] + missing[DUE // 4:]))
        if not self.queue and last and now - self.told >= PROBE_SECONDS:
            self.queue = [last[0]]
