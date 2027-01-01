"""Publish two DFB match reports on their existing Open Matchday observations.

Use --mode repair-open-matchday-periods --dry-run, then --at-most 2
--plan-sha256 <plan_sha256>. Only the successful write returns the receipt
for rollback-open-matchday-periods --at-most 2 --plan-sha256 <rollback_sha256>.
Neither operation creates a match, changes a final or lends a provider key.
"""

from hashlib import sha256
import json
import re
from typing import NamedTuple

import psycopg
from psycopg.rows import dict_row

from ..store import Store
from . import SourceError, cup_periods, snapshot


# Reviewed links to the DFB reports (2418337, 2418318) in dfb_pokal_periods.json.
# Same away, different home identities. Round "1" alone is not evidence of a pair.
_SEASON = "2026/2027"
_CUP = f"open-matchday:GER_CUP_dfb-pokal:{_SEASON}"
_NATIVE = f"openligadb:germany-cup:{_SEASON}"
_DAY = "2026-08-24"
_PAIRS = {
    "81862": ("VSG Altglienicke Berlin", "VfL Wolfsburg", "VSG Altglienicke", "VfL Wolfsburg"),
    "81843": ("Hallescher FC", "FC Schalke 04", "Hallescher FC", "Schalke 04"),
}
_OPTA = ("a8dq4bbgb3osq0leiu2og6m8k", "18a3r3xjq2heoy0u127k92ab5", "cz4a6wmzx2obyisadhgaccx7b")
_PROOF = "c585c8be59f41c83b557165029859cabcd92d98df1b3e21ea55e48ffb815f167"
_TARGET = {k: f"GER_CUP_dfb-pokal:{_SEASON}:{_DAY}|{home}|{away}" for k, (_, _, home, away) in _PAIRS.items()}


def _digest(obj):
    return sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def _require(ok, reason):
    if not ok:
        raise SourceError("PERIODS_CONFLICT", reason)


def _reports():
    book = {key: cup_periods.DECISIONS.get(key) for key in _PAIRS}
    _require(_digest(book) == _PROOF, "DFB evidence")
    return book


def _fields(proof):
    parts = cup_periods.score_columns(proof["official"])
    return {k: v for k, v in parts.items() if k not in ("home_score", "away_score")}


def _confirm(provider, conn, expected):
    """Today's active keys must also agree with the sealed identities and later reviews."""
    from ..panna.reviewed_own_goals import confirmed_owners

    _require(confirmed_owners(conn, set(expected), provider=provider) == expected, "Disputed " + provider + " identity")


def protected(stored):
    """Keep the original holders before duplicate resolution can remove or rename them."""
    return {key: old for key in _TARGET.values() if (old := stored.get(key))
            and old["source"] == "open_matchday" and ("open_matchday", key) not in snapshot.RETRACTIONS
            and any(old[s + f] is not None for s in ("home", "away") for f in ("_score_90", "_score_et", "_penalty_score"))}


def guard_replay(conn, cup_key, stored, retained, incoming, elsewhere):
    """A later table may omit the periods. Never retain them under a changed score or owner."""
    # A live key held outside its reviewed edition may neither be pulled
    # back by the table nor be absorbed by an unrelated edition's import.
    _require(not protected(elsewhere) and (not stored or cup_key == _CUP), "Reviewed fixture changed edition")
    if not stored:
        return
    expected = {}
    for native, key in _TARGET.items():
        old, row = stored.get(key), incoming.get(key)
        if not old:
            continue
        # A newly encountered Opta observation may otherwise redirect the
        # target before the ordinary snapshot guard sees that it is gone.
        _require(key in retained and retained[key]["id"] == old["id"], key)
        if not row:
            continue
        proof = _reports()[native]
        official = proof["official"]
        half = [row["home_score_ht"], row["away_score_ht"]]
        _require(old["keys"] == [["open_matchday", key, True]]
                 and row["status"] == old["status"] == "finished" and row["date"] == old["match_date"] == _DAY
                 and (row["home"], row["away"]) == _PAIRS[native][2:] and row["round"] == "1"
                 and [row["home_score"], row["away_score"]] == [old["home_score"], old["away_score"]] == official["et"]
                 and half in ([None, None], official["ht"])
                 and all(old[column] == value for column, value in _fields(proof).items()), key)
        teams = dict(conn.execute("""SELECT provider_key,entity_id FROM core.provider_ids
            WHERE provider='open_matchday' AND entity_type='team' AND provider_key=ANY(%s) AND is_current FOR SHARE""",
                                  (["name:" + side for side in _PAIRS[native][2:]],)))
        _require(all(teams.get("name:" + row[side]) == old[side + "_team_id"] for side in ("home", "away")), key)
        expected["match", key] = old["id"]
        expected.update({("team", k): ident for k, ident in teams.items()})
    _confirm("open_matchday", conn, expected)


_PARENTS = """
SELECT k.provider_key,to_jsonb(m) AS fixture,m.xmin::text AS row_version,c.cup_key,c.competition_id,r.name AS round,
       r.xmin::text AS round_version,h.xmin::text AS home_version,a.xmin::text AS away_version
FROM core.provider_ids k JOIN core.matches m ON m.id=k.entity_id
JOIN core.competition_seasons c ON c.id=m.competition_season_id AND c.season_id=m.season_id
JOIN core.rounds r ON r.competition_season_id=c.id AND r.id=m.round_id
JOIN core.teams h ON h.id=m.home_team_id JOIN core.teams a ON a.id=m.away_team_id
WHERE k.entity_type='match' AND k.is_current AND ((k.provider='open_matchday' AND k.provider_key=ANY(%s))
     OR (k.provider='openligadb' AND k.provider_key=ANY(%s)))
  AND m.season_id=%s AND m.match_date=%s AND m.status='finished' AND NOT coalesce(m.date_unverified,false)
  AND c.native_label=%s AND c.archive_key IS NULL AND m.archive_key IS NULL
  AND m.home_team_id<>m.away_team_id AND h.merged_into IS NULL AND a.merged_into IS NULL
  AND m.computed_extra_time IS NULL AND m.computed_shootout IS NULL AND m.decided_on_penalties IS NULL
  AND NOT EXISTS (SELECT FROM core.match_redirects x WHERE x.old_match_id=m.id OR x.match_id=m.id)
  AND NOT EXISTS (SELECT FROM core.match_score_selections x WHERE x.match_id=m.id)
  AND NOT EXISTS (SELECT FROM core.team_side_corrections x WHERE x.match_id=m.id)
  AND NOT EXISTS (SELECT FROM core.archive_match_attestations x WHERE x.match_id=m.id AND x.season_id=m.season_id)
  AND NOT EXISTS (SELECT FROM ops.archive_removals x WHERE x.kind='match' AND x.id=m.id)
  AND NOT EXISTS (SELECT FROM core.matches other WHERE other.competition_season_id=c.id
      AND other.id<>m.id AND other.match_date=m.match_date
      AND (other.home_team_id IN (h.id,a.id) OR other.away_team_id IN (h.id,a.id)))
ORDER BY m.id"""

_LINKS = """
SELECT p.entity_type::text,p.entity_id,p.provider::text,p.provider_key,p.is_current,p.xmin::text
FROM core.provider_ids p
WHERE (p.entity_type='match' AND p.entity_id=ANY(%s))
   OR (p.entity_type='team' AND p.entity_id=ANY(%s) AND p.provider IN ('open_matchday','openligadb','opta'))
   OR (p.entity_type='competition' AND p.entity_id=%s AND p.provider='opta')
ORDER BY p.entity_type,p.entity_id,p.provider,p.provider_key"""

_EVENTS = """
SELECT match_id,seq,minute,period::text,team_id,minute_added,score_disagreement,score_home,score_away,xmin::text
FROM core.match_events WHERE season_id=%s AND match_id=ANY(%s)
  AND (match_id<>%s OR event_type='goal')
ORDER BY match_id,seq"""


class _Plan(NamedTuple):
    rows: dict
    empty: bool
    evidence: str
    details: list

    @property
    def stamp(self):
        return _digest([self.rows, self.evidence])


def _plan(conn, lock):
    book = _reports()
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(_PARENTS + (" FOR UPDATE OF m FOR SHARE OF c,r,k,h,a" if lock else ""),
                    (list(_TARGET.values()), list(_PAIRS), 2026, _DAY, _SEASON))
        rows = {r["provider_key"]: r.pop("fixture") | r for r in cur}
    _require(rows.keys() == set(_PAIRS) | set(_TARGET.values()), "Missing, ambiguous or protected fixture")
    targets = [rows[key] for key in _TARGET.values()]
    ids = sorted(r["id"] for r in rows.values())
    teams = {r[side + "_team_id"] for r in rows.values() for side in ("home", "away")}
    _require(len(set(ids)) == 4 and len(teams) == 6, "Unreviewed identities")
    share = " FOR SHARE" if lock else ""
    links = conn.execute(_LINKS + (" FOR SHARE OF p" if lock else ""),
                         (ids, sorted(teams), targets[0]["competition_id"])).fetchall()
    _require(all(current for *_, current, version in links), "Retired key")
    for source in sorted({p[2] for p in links}):
        _confirm(source, conn, {(kind, key): ident for kind, ident, provider, key, *_ in links if provider == source})
    owners = {(kind, ident, provider): key for kind, ident, provider, key, *_ in links}
    _require(owners.get(("competition", targets[0]["competition_id"], "opta")) == "DFB_Pokal", "Cup owner")
    families = conn.execute("""SELECT match_id,family::text,provider::text,xmin::text FROM ops.family_provenance
                               WHERE match_id=ANY(%s) ORDER BY match_id,family""" + share, (ids,)).fetchall()
    halle = rows["81843"]
    _require(all(mid == halle["id"] and source == "opta" for mid, _, source, _ in families)
             and {"summary", "events"} <= {family for _, family, *_ in families}, "Changed family ownership")
    # The Opta-owned report has independent goals. The other three have no event streams.
    events = conn.execute(_EVENTS + share, (2026, ids, halle["id"])).fetchall()
    goals = [(2, 44, "first_half"), (6, 61, "second_half"), (14, 80, "second_half"),
             (19, 90, "second_half"), (20, 97, "extra_time"), (21, 105, "extra_time"), (23, 116, "extra_time")]
    expected_goals = [(halle["id"], seq, minute, period, halle["home_team_id" if seq in (2, 19) else "away_team_id"],
                       None, None, None, None) for seq, minute, period in goals]
    _require([event[:-1] for event in events] == expected_goals, "Changed goal evidence")
    sparse = [i for i in ids if i != halle["id"]]
    _require(not conn.execute("""SELECT 1 FROM core.shots WHERE season_id=%s AND match_id=ANY(%s)
                                 UNION ALL SELECT 1 FROM core.match_actions WHERE season_id=%s AND match_id=ANY(%s)
                                 LIMIT 1""", (2026, sparse, 2026, sparse)).fetchone(), "New shot or action evidence")
    empty, details = [], []
    for key, proof in book.items():
        original, copy = rows[key], rows[_TARGET[key]]
        _require(original["away_team_id"] == copy["away_team_id"] and original["home_team_id"] != copy["home_team_id"], key)
        for row, name, provider, sides, cup, stage in (
            (original, key, "openligadb", proof["sides"], _NATIVE, "Premier tour"),
            (copy, _TARGET[key], "open_matchday", ["name:" + s for s in _PAIRS[key][2:]], _CUP, "1"),
        ):
            mid = row["id"]
            keys = sorted([owner, k, True] for (kind, ident, owner), k in owners.items() if kind == "match" and ident == mid)
            expected = [[provider, name, True]]
            if mid == halle["id"]:
                expected.append(["opta", _OPTA[0], True])
                _require([owners.get(("team", row[s + "_team_id"], "opta")) for s in ("home", "away")] == list(_OPTA[1:]), key)
            _require(keys == expected and row["source"] == ("opta" if mid == halle["id"] else provider)
                     and row["cup_key"] == cup and row["round"] == stage
                     and [owners.get(("team", row[s + "_team_id"], provider)) for s in ("home", "away")] == sides
                     and (row["home_team_name"], row["away_team_name"]) == (_PAIRS[key][:2] if row is original else _PAIRS[key][2:])
                     and [row["home_score"], row["away_score"]] == proof["official"]["et"], key)
            row["keys"] = keys
        fields = _fields(proof)
        _require(all(original[k] == v for k, v in fields.items()), key)
        missing = all(copy[k] is None for k in fields)
        _require(missing or all(copy[k] == v for k, v in fields.items()), key)
        empty.append(missing)
        p = proof["official"]
        details.append(dict(target=copy["id"], witness=original["id"], dfb=proof["dfb_id"],
                            half=p["ht"], regulation=p["ft"], extra=p["et"], penalties=p["p"]))
    _require(len(set(empty)) == 1, "Partial recovery")
    return _Plan(rows, empty[0], _digest([_PROOF, links, families, events]), details)


def repair(conn, *, dry_run, at_most, plan_sha256, rollback=False):
    """Both fully reviewed observations or neither. Rollback requires the exact applied row versions."""
    report = dict(status="ok", dry_run=dry_run, rollback=rollback, matches=0, updated=0)
    if (dry_run and (rollback or at_most is not None or plan_sha256 is not None)
            or not dry_run and (type(at_most) is not int or not 1 <= at_most <= len(_PAIRS)
                                or not re.fullmatch("[0-9a-f]{64}", plan_sha256 or ""))):
        return report | {"status": "invalid_scope"}
    try:
        with conn.transaction():
            conn.execute("SET LOCAL lock_timeout='3s'")
            for scope in ("vega_v2_panna_sync", _CUP, _NATIVE):
                if not conn.execute("SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0))", (scope,)).fetchone()[0]:
                    return report | {"status": "busy"}
            before = _plan(conn, not dry_run)
            changes = before.details if before.empty != rollback else []
            report.update(matches=len(changes), changes=changes, plan_sha256=_digest(["repair", before.stamp]))
            if dry_run:
                return report
            if len(changes) > at_most:
                return report | {"status": "over_limit"}
            if not changes or plan_sha256 != _digest(["rollback" if rollback else "repair", before.stamp]):
                return report | {"status": "changed"}
            store = Store(conn)
            expected = before.rows.copy()
            written_at, = conn.execute("SELECT to_jsonb(now())").fetchone()
            for key, locator in _TARGET.items():
                target = before.rows[locator]
                fields = _fields(cup_periods.DECISIONS[key])
                if rollback:
                    fields = dict.fromkeys(fields)
                expected[locator] = dict(target, **fields, revision=target["revision"] + 1, updated_at=written_at)
                snapshot.write(conn, "open_matchday", locator, fields, target)
                store._dirty(target["id"], target["competition_season_id"],
                             [(None, target[s + "_team_id"]) for s in ("home", "away")], edition_wide=False)
            edition = before.rows[next(iter(_TARGET.values()))]["competition_season_id"]
            conn.execute("UPDATE core.competition_seasons SET cup_updated_at=now() WHERE id=%s", (edition,))
            store._flush_dirty_scopes()
            store._flush_versions()
            # Claims exclude other writers, but a trigger can still change
            # another column or a witness in our own transaction. Only the
            # two physical row versions are assigned by PostgreSQL itself.
            after = _plan(conn, False)
            for locator in _TARGET.values():
                expected[locator]["row_version"] = after.rows[locator]["row_version"]
            _require(after.rows == expected and after.evidence == before.evidence and after.empty == rollback,
                     "Unexpected postimage")
            if not rollback:
                report["rollback_sha256"] = _digest(["rollback", after.stamp])
            return report | {"updated": len(changes)}
    except SourceError as exc:
        return report | {"status": "held", "reason": exc.detail}
    except psycopg.Error as exc:
        return report | {"status": "database_error", "code": exc.sqlstate}
