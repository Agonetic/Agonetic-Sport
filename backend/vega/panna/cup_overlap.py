"""Only fill missing cup clocks and shoot-outs on independently identified archive/Opta overlaps.

A title ending in i.E. counts successes. It says nothing about the duration
of the game, and it cannot settle a later administrative decision.
"""

from collections import defaultdict
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit


BOOK = Path(__file__).parent.parent / "sources/data/reviewed_cup_overlap.json"
_PROOF = "766907da13bfbaa831222dbf029911746e8f1e461a9537640b7c43425c979e47"


def sheets():
    """The reviewed book binds the raw lines, public references and both team keys."""
    raw = BOOK.read_bytes()
    if hashlib.sha256(raw).hexdigest() != _PROOF:
        raise ValueError("Unreviewed cup overlap evidence")
    data = json.loads(raw)
    seen = set()
    for r in data["sheets"]:
        fixture = r["fixture"]
        proof = r["overlap"]
        score, regular, extra, kicks = r["result"]
        printed = tuple(map(int, proof["printed"].split("-")))
        confirmed = tuple(map(int, kicks.split("-")))
        if (fixture in seen or not fixture.startswith(f'{r["archive"]}:{r["date"]}:')
                or r["archive"].removeprefix("g:") + ".csv.gz" not in data["files"]
                or r.get("cup") or r.get("pitch") or r["before"] != [score, None, None, None]
                or regular != score or extra not in (None, score) or len(set(score.split("-"))) != 1
                or len({urlsplit(url).hostname for url in r["sources"]}) < 2
                or (printed != confirmed and not proof.get("reason"))
                or (printed[0] - printed[1]) * (confirmed[0] - confirmed[1]) <= 0):
            raise ValueError("Cup evidence changes the result or the qualifier")
        seen.add(fixture)
    return data["sheets"]


_GOALS = """SELECT match_id,seq,team_id,minute,period::text,coalesce(is_own_goal,false),
                  minute_added,is_penalty,score_disagreement
           FROM core.match_events WHERE season_id=%s::smallint AND match_id=ANY(%s::integer[])
             AND event_type='goal' ORDER BY match_id,seq"""

# A file containing no individual attempts cannot arbitrate another feed's
# attempts. Probe a single partition per season and stop at the first witness.
_CHECKS = """SELECT m.id,m.computed_extra_time IS NULL
              AND kicks.found IS NULL AND late.found IS NULL
              AND NOT EXISTS (SELECT 1 FROM core.match_redirects x WHERE x.match_id=m.id)
              AND NOT EXISTS (SELECT 1 FROM ops.archive_removals x WHERE x.kind='match' AND x.id=m.id)
             FROM (SELECT %s::smallint AS sid, %s::integer[] AS ids) scope
             JOIN core.matches m ON m.season_id=scope.sid AND m.id=ANY(scope.ids)
             LEFT JOIN LATERAL (
                 SELECT true AS found FROM core.shots s
                 WHERE s.season_id=scope.sid AND s.match_id=m.id LIMIT 1
             ) kicks ON true
             LEFT JOIN LATERAL (
                 SELECT true AS found FROM core.match_actions a
                 WHERE a.season_id=scope.sid AND a.match_id=m.id AND a.period_code IN (3,4,5) LIMIT 1
             ) late ON true
             ORDER BY m.id"""


def verify(conn, changes, held, lock):
    """Compare the original goal sequence, independently from the declared result."""
    grouped = defaultdict(dict)
    for c in changes:
        grouped[c.sid][c.mid] = c
    accepted = []
    for sid, games in sorted(grouped.items()):
        mids = sorted(games)
        query = """SELECT match_id,family::text,provider::text FROM ops.family_provenance
                   WHERE match_id=ANY(%s::integer[]) AND family IN ('summary','events','shots')
                   ORDER BY match_id,family"""
        families = defaultdict(dict)
        for mid, family, source in conn.execute(query + (" FOR SHARE" if lock else ""), (mids,)):
            families[mid][family] = source
        # A reviewed match can acquire real attempts, lineups and corrections
        # to its goal list. Keep the replay protection for its exact published
        # scores. Absence of other evidence is a condition for the first write.
        pending = []
        for mid, c in games.items():
            if (families[mid].get("summary") != "opta" or not c.decider or c.computed is not None):
                held[c.key] = "overlap"
            elif c.before == c.sheet["result"]:
                accepted.append(c)
            else:
                pending.append(mid)
        if not pending:
            continue
        checked = dict(conn.execute(_CHECKS, (sid, pending)))
        goals = defaultdict(list)
        for mid, seq, team, minute, period, own, added, penalty, disagreement in conn.execute(
                _GOALS + (" FOR SHARE" if lock else ""), (sid, pending)):
            c = games[mid]
            side = 0 if team == c.home else 1 if team == c.away else None
            if added is not None or penalty or disagreement is not None:
                checked[mid] = False
            goals[mid].append([seq, side, minute, period, own])
        for mid in pending:
            c = games[mid]
            proof = c.sheet["overlap"]
            expected = {"summary": "opta"}
            if proof["events"]:
                expected["events"] = "opta"
            if (not checked.get(mid) or families[mid] != expected
                    or list(c.half) != proof["half"] or goals[mid] != proof["goals"]):
                held[c.key] = "overlap"
            else:
                accepted.append(c)
    return sorted(accepted)


def write(conn, changes):
    """Never include the result, inferred fields, provider or qualification marker in SET."""
    values = [(c.mid, c.revision, *sum(c.sheet["result"][1:], ())) for c in changes]
    changed = conn.execute(
        """UPDATE core.matches m SET home_score_90=q.h,away_score_90=q.a,
                  home_score_et=q.he,away_score_et=q.ae,home_penalty_score=q.hp,away_penalty_score=q.ap,
                  revision=m.revision+1,updated_at=now()
           FROM unnest(%s::integer[],%s::integer[],%s::smallint[],%s::smallint[],
                       %s::smallint[],%s::smallint[],%s::smallint[],%s::smallint[])
             AS q(id,rev,h,a,he,ae,hp,ap)
           WHERE m.id=q.id AND m.revision=q.rev AND m.status='finished' AND m.source='opta'
             AND (m.home_score,m.away_score)=(q.h,q.a) AND m.decided_on_penalties IS TRUE
             AND m.computed_extra_time IS NULL AND m.computed_shootout IS NULL
             AND num_nonnulls(m.home_score_90,m.away_score_90,m.home_score_et,m.away_score_et,
                              m.home_penalty_score,m.away_penalty_score)=0""", tuple(map(list, zip(*values))))
    if changed.rowcount != len(changes):
        raise RuntimeError("The reviewed cup scope changed")


def repair(conn, *, dry_run, at_most, plan_sha256, key):
    from . import reviewed_results
    return reviewed_results.repair(conn, dry_run=dry_run, at_most=at_most, plan_sha256=plan_sha256,
                                   key=key, overlap=True)
