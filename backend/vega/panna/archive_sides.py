"""Repair only independently identified, one-label archive fixtures.

The reviewed Worldclub files and CSV line numbers identify the source goals.
Each sheet binds the original unparsed label, ordered scorer/clock/score facts,
and a beneficiary per goal checked against both its source club and the score
increment. A club key also needs its reviewed owner and a second archive sheet.
No name search, club creation or reassignment of a provider key is permitted.
"""

from collections import Counter, defaultdict
from functools import cache
import hashlib
import json
from pathlib import Path
import re
import unicodedata
from typing import NamedTuple


BOOK = Path(__file__).resolve().parents[1] / "sources/data/reviewed_archive_sides.json"
_PROOF = "c805915a77e9a3269d1bb3f69f83891863ffb87989005ae7d9d07149042c52d8"


class Sheet(NamedTuple):
    mid: int
    season: int
    legacy: int
    edition: str
    home: str
    away: str
    beneficiaries: str
    lines: list
    label_sha256: str
    goals_sha256: str


class Club(NamedTuple):
    owner: int
    name: str
    current: bool
    witness: int


def _digest(items):
    return hashlib.sha256(json.dumps(items, separators=(",", ":"), ensure_ascii=False, sort_keys=True).encode()).hexdigest()


@cache
def _book():
    raw = BOOK.read_bytes()
    if hashlib.sha256(raw).hexdigest() != _PROOF:
        raise ValueError("unreviewed archive side manifest")
    data = json.loads(raw)
    data["sheets"] = {key: Sheet(*row) for key, row in data["sheets"].items()}
    data["clubs"] = {key: Club(*row) for key, row in data["clubs"].items()}
    return data


def _country(key):
    return _book()["files"][f"worldclub/goals/{key.split(':')[1]}.csv.gz"][0]


def normalize(value):
    """The archive loader's exact historical key function (including its ASCII folding)."""
    folded = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", folded).strip()


def _alias(country, name):
    return f"archive:{normalize(country)}:{normalize(name)}"


def _keys(key, sheet):
    return [_alias(_country(key), name) for name in (sheet.home, sheet.away)]


def replay_hold(match, before, loader, edition_id, incoming):
    """Run before the ordinary loader can create a club or overwrite its goals."""

    key = match["key"]
    if not key.startswith("g:"):
        return
    row = before and before["row"]
    if (row and not row["away_team_name"] and row["home_team_id"] is not None
            and " vs. " in (row["home_team_name"] or "")):
        return "unreviewed_sides"
    if row:
        # A reviewed match can have a different owner than its name key.
        # The identity job deliberately leaves that key alone while any
        # related correction is held. Do not reassign the goals by that key.
        if not hasattr(loader, "corrected_sides"):
            loader.corrected_sides = {k for (k,) in loader.conn.execute("""
                SELECT m.archive_key FROM core.team_side_corrections c
                JOIN core.matches m ON m.id=c.match_id AND m.season_id=c.season_id
                WHERE c.season_id=%s AND m.archive_key IS NOT NULL""", (int(row["season_id"]),))}
        if key in loader.corrected_sides:
            return "reviewed_sides"
    book = _book()
    if key in book["held"]:
        return "unreviewed_sides"
    sheet = book["sheets"].get(key)
    if not sheet or not row:
        return
    if ((match.get("team1"), match.get("team2"), match.get("country"), match.get("competitionId"))
            != (sheet.home, sheet.away, _country(key), sheet.edition)
            or (row["home_team_name"], row["away_team_name"]) != (sheet.home, sheet.away)
            or row["competition_season_id"] != str(edition_id) or row["match_date"] != match.get("date")):
        return "fixture_change"
    owners = [loader._key("team", alias) for alias in _keys(key, sheet)]
    if (None in owners or owners[0] == owners[1]
            or list(map(str, owners)) != [row["home_team_id"], row["away_team_id"]]):
        return "fixture_change"
    stored = before["goals"]
    # A separately reviewed projection can move Rada to 91'. A replay of
    # the original feed must never move him back to the ambiguous 90'.
    if (sheet.mid == 617004 and len(stored) == len(incoming) == 3
            and stored[1][2:5] == ["90", None, "Ionuţ Rada"] and stored[1][7] == "90"
            and incoming[1][2] == incoming[1][7] == "91"):
        incoming[1][2] = incoming[1][7] = "90"
    if incoming != stored:
        return "reviewed_goals"


_SHEETS = """
SELECT m.id,m.season_id,m.archive_key,m.revision,m.competition_season_id,m.xmin::text,
       m.home_team_id,m.away_team_id,m.home_team_name,m.away_team_name,
       m.home_score,m.away_score,m.source::text,cs.archive_key,cs.archive_country,m.match_date::text,
       m.status IS DISTINCT FROM 'finished' OR m.date_unverified IS NOT NULL
       OR m.decided_on_penalties IS NOT NULL OR m.computed_shootout IS NOT NULL
       OR m.home_score_ht IS NOT NULL OR m.away_score_ht IS NOT NULL
       OR m.home_score_90 IS NOT NULL OR m.away_score_90 IS NOT NULL
       OR m.home_score_et IS NOT NULL OR m.away_score_et IS NOT NULL
       OR m.home_penalty_score IS NOT NULL OR m.away_penalty_score IS NOT NULL
       OR EXISTS (SELECT 1 FROM core.archive_match_attestations a
                  WHERE a.match_id=m.id OR a.former_id=m.id OR (a.season_id=m.season_id AND a.former_key=m.archive_key))
       OR EXISTS (SELECT 1 FROM core.match_redirects r WHERE r.old_match_id=m.id OR r.match_id=m.id)
       OR EXISTS (SELECT 1 FROM core.match_score_selections s WHERE s.match_id=m.id)
       OR EXISTS (SELECT 1 FROM core.team_side_corrections a WHERE a.match_id=m.id)
       OR EXISTS (SELECT 1 FROM ops.family_provenance f WHERE f.match_id=m.id)
       OR EXISTS (SELECT 1 FROM core.provider_ids p WHERE p.entity_type='match' AND p.entity_id=m.id
                  AND p.provider IN ('pitchapi','opta'))
FROM core.matches m JOIN core.competition_seasons cs ON cs.id=m.competition_season_id AND cs.season_id=m.season_id
WHERE m.id=ANY(%s::integer[]) ORDER BY m.id
"""

_EVENTS = """
SELECT match_id,seq,source_minute,minute,minute_added,player_name,score_home,score_away,team_id,
       event_type IS DISTINCT FROM 'goal' OR period IS NOT NULL OR score_disagreement IS NOT NULL
       OR player_id IS NOT NULL OR related_player_id IS NOT NULL OR is_own_goal IS NOT NULL OR is_penalty IS NOT NULL,
       xmin::text
FROM core.match_events WHERE season_id=%s AND match_id=ANY(%s::integer[]) ORDER BY match_id,seq
"""

# The guard mirrors identity_live_keys but reads the actual key rows under a
# shared lock. Historic Vega aliases additionally need a current external key.
_LINKS = """
SELECT p.provider_key,p.entity_id,p.is_current,t.name,p.provider::text,p.xmin::text,t.xmin::text,
       t.merged_into IS NOT NULL OR blocked.entity_id IS NOT NULL
       OR EXISTS (SELECT 1 FROM ops.identity_review r WHERE r.entity_type=p.entity_type AND r.provider=p.provider
                  AND r.provider_key=p.provider_key AND r.status='ignored')
       OR EXISTS (SELECT 1 FROM ops.identity_baseline_keys b WHERE b.entity_type=p.entity_type AND b.provider=p.provider
                  AND b.provider_key=p.provider_key AND (b.withheld OR b.redirected OR b.entity_id<>p.entity_id))
       OR EXISTS (SELECT 1 FROM ops.identity_corrected_keys c WHERE c.entity_type=p.entity_type AND c.provider=p.provider
                  AND c.provider_key=p.provider_key AND (c.entity_id,c.is_current) IS DISTINCT FROM (p.entity_id,p.is_current))
       OR EXISTS (SELECT 1 FROM ops.native_identity_conflicts n WHERE n.entity_type=p.entity_type
                  AND n.provider=p.provider AND n.provider_key=p.provider_key)
       OR EXISTS (SELECT 1 FROM ops.native_identity_additions n WHERE n.entity_type=p.entity_type AND n.provider=p.provider
                  AND n.provider_key=p.provider_key AND (n.retired_at IS NOT NULL OR n.entity_id<>p.entity_id))
FROM core.provider_ids p JOIN core.teams t ON t.id=p.entity_id
LEFT JOIN ops.identity_blocked_entities blocked ON blocked.entity_type='team' AND blocked.entity_id=p.entity_id
WHERE p.entity_type='team' AND p.entity_id=ANY(%s::integer[]) AND (p.provider='vega' OR p.is_current)
ORDER BY p.entity_id,p.provider,p.provider_key
"""

_WITNESSES = """
SELECT id,home_team_id,home_team_name,away_team_id,away_team_name,xmin::text FROM core.matches
WHERE id=ANY(%s::integer[]) AND archive_key IS NOT NULL AND home_team_id <> away_team_id
AND home_team_name IS NOT NULL AND away_team_name IS NOT NULL ORDER BY id
"""

class Patch(NamedTuple):
    mid: int
    season: int
    key: str
    old: int
    home_id: int
    away_id: int
    home: str
    away: str
    teams: list


def _owners(conn, candidates, lock):
    book = _book()["clubs"]
    aliases = {k for row, sheet in candidates for k in _keys(row[2], sheet)}
    ids = {book[k].owner for k in aliases} | {sheet.legacy for _, sheet in candidates}
    links = defaultdict(list)
    for link in conn.execute(_LINKS + (" FOR SHARE OF p,t" if lock else ""), (sorted(ids),)):
        links[link[1]].append(link)

    witnesses = {r[0]: r for r in conn.execute(_WITNESSES + (" FOR SHARE" if lock else ""),
                                              (sorted({book[k].witness for k in aliases}),))}
    verified = {}
    for key in aliases:
        owner, name, current, witness = book[key]
        evidence = witnesses.get(witness)
        if not evidence or not any(evidence[i] == owner and _alias(key.split(":")[1], evidence[i+1]) == key
                                   for i in (1, 3)):
            continue
        keys = links[owner]
        if not any(r[:5] == (key, owner, current, name, "vega") and not r[-1] for r in keys):
            continue
        if not current and not any(r[4] != "vega" and r[2] and not r[-1] for r in keys):
            continue
        verified[key] = (keys, evidence)
    for row, sheet in candidates:
        key = _alias(_country(row[2]), row[8])
        keys = links[sheet.legacy]
        if len(keys) == 1 and keys[0][:5] == (key, sheet.legacy, True, row[8], "vega") and not keys[0][-1]:
            verified[key] = keys
    return verified


def _reason(row, sheet, *, owners=None):
    mid, season, key, revision, _, _, home_id, away_id, home, away, h, a, source, edition, country, day, protected = row
    if sheet is None or mid != sheet.mid or season != sheet.season:
        return "fixture"
    if (source != ("worldclub" if sheet.edition.startswith("g:") else "engsoccerdata")
            or (edition, country, day) != (sheet.edition, _country(key), key.split(":")[2])
            or (h, a) != (sheet.beneficiaries.count("h"), sheet.beneficiaries.count("a"))):
        return "fixture"
    if owners is None:
        owners = [_book()["clubs"][k].owner for k in _keys(key, sheet)]
    if [home_id, away_id] == owners and (home, away) == (sheet.home, sheet.away):
        return "known"
    if protected:
        return "protected"
    if (revision != 1 or home_id != sheet.legacy or away_id is not None or away is not None or not home
            or len(set(owners + [home_id])) != 3 or hashlib.sha256(home.encode()).hexdigest() != sheet.label_sha256):
        return "changed"


def _complete(sheet, events):
    if (len(events) != len(sheet.lines) or len(events) != len(sheet.beneficiaries)
            or _digest([r[:7] for r in events]) != sheet.goals_sha256):
        return False
    h = a = 0
    for i, (event, side) in enumerate(zip(events, sheet.beneficiaries)):
        h += side == "h"
        a += side == "a"
        if event[0] != i or event[5:9] != (h, a, sheet.legacy, False):
            return False
    return True


def _plan(conn, *, lock):
    book = _book()
    sheets = book["sheets"]
    rows = conn.execute(_SHEETS + (" FOR UPDATE OF m FOR SHARE OF cs" if lock else ""),
                        (sorted(s.mid for s in sheets.values()),)).fetchall()
    held = Counter()
    candidates = []
    for row in rows:
        sheet = sheets.get(row[2])
        reason = _reason(row, sheet)
        if reason:
            held[reason] += 1
        else:
            candidates.append((row, sheet))
    owners = _owners(conn, candidates, lock) if candidates else {}
    seasons = defaultdict(list)
    for row, sheet in candidates:
        home, away = _keys(row[2], sheet)
        old = _alias(_country(row[2]), row[8])
        if any(k not in owners for k in (home, away, old)):
            held["identity"] += 1
        else:
            seasons[sheet.season].append((row, sheet, home, away))

    changes, facts = [], []
    for season, fixtures in sorted(seasons.items()):
        events = defaultdict(list)
        for event in conn.execute(_EVENTS + (" FOR UPDATE" if lock else ""),
                                  (season, [s.mid for _, s, _, _ in fixtures])):
            events[event[0]].append(event[1:])
        for row, sheet, home, away in fixtures:
            if not _complete(sheet, events[sheet.mid]):
                held["events"] += 1
                continue
            h, a = book["clubs"][home].owner, book["clubs"][away].owner
            teams = [h if side == "h" else a for side in sheet.beneficiaries]
            changes.append(Patch(sheet.mid, season, row[2], sheet.legacy, h, a, sheet.home, sheet.away, teams))
            facts.append([row, events[sheet.mid]])
    changes.sort()
    report = dict(status="ok", matches=len(changes), goals=sum(len(r.teams) for r in changes),
                  known=held.pop("known", 0), held=dict(held), absent=len(sheets)-len(rows), excluded=len(book["held"]),
                  targets_sha256=_digest([[r.mid, r.key, r.home_id, r.away_id, r.teams] for r in changes]),
                  plan_sha256=_digest([_PROOF, changes, owners, facts]))
    return report, changes


def _apply(conn, changes):
    result = conn.execute("""
        UPDATE core.matches m SET home_team_id=v.h,away_team_id=v.a,home_team_name=v.home,away_team_name=v.away,
                                  revision=m.revision+1,updated_at=now()
        FROM unnest(%s::integer[],%s::integer[],%s::integer[],%s::text[],%s::text[],%s::integer[]) v(mid,h,a,home,away,old)
        WHERE m.id=ANY(%s::integer[]) AND m.id=v.mid AND m.home_team_id=v.old AND m.away_team_id IS NULL AND m.away_team_name IS NULL
        RETURNING m.id,m.home_team_id,m.away_team_id,m.home_team_name,m.away_team_name""",
        tuple([getattr(p, field) for p in changes] for field in ("mid", "home_id", "away_id", "home", "away", "old", "mid")))
    if sorted(result.fetchall()) != [(p.mid, p.home_id, p.away_id, p.home, p.away) for p in changes]:
        raise RuntimeError("archive fixture changed under lock")
    seasons = defaultdict(list)
    for p in changes:
        seasons[p.season].extend((p.mid, seq, team, p.old) for seq, team in enumerate(p.teams))
    for sid, events in sorted(seasons.items()):
        result = conn.execute("""
            UPDATE core.match_events e SET team_id=v.team
            FROM unnest(%s::integer[],%s::smallint[],%s::integer[],%s::integer[]) v(mid,seq,team,old)
            WHERE e.season_id=%s AND e.match_id=ANY(%s::integer[]) AND e.match_id=v.mid
              AND e.seq=v.seq AND e.team_id=v.old AND e.event_type='goal'
            RETURNING e.match_id,e.seq,e.team_id""", (*map(list, zip(*events)), sid, sorted({e[0] for e in events})))
        if sorted(result.fetchall()) != [e[:3] for e in events]:
            raise RuntimeError("archive events changed under lock")
    conn.execute("""
        INSERT INTO ops.resource_versions(resource_kind, resource_id)
        SELECT 'archive_season',sid FROM unnest(%s::int[]) AS t(sid) ORDER BY sid
        ON CONFLICT (resource_kind,resource_id) DO UPDATE SET
            version=ops.resource_versions.version+1, updated_at=now()""", (sorted(seasons),))


def repair(conn, *, dry_run=False, at_most=None, plan_sha256=None):
    return _repair(conn, _plan, 1000, dry_run=dry_run, at_most=at_most, plan_sha256=plan_sha256)


def _repair(conn, plan, limit, *, dry_run, at_most, plan_sha256, apply=_apply):
    """One bounded writer for reviewed side and beneficiary changes."""
    import psycopg
    from .missing_shot_periods import _LOCK

    if (dry_run and (at_most is not None or plan_sha256 is not None)) or (not dry_run and (
            type(at_most) is not int or not 1 <= at_most <= limit or not re.fullmatch("[0-9a-f]{64}", plan_sha256 or ""))):
        return {"status": "invalid_scope"}
    try:
        with conn.transaction():
            conn.execute("SET LOCAL lock_timeout='2s'")
            if dry_run:
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            elif not conn.execute(f"""SELECT pg_try_advisory_xact_lock({_LOCK})
                                    AND pg_try_advisory_xact_lock(hashtext('vega.archives.apply'))""").fetchone()[0]:
                return {"status": "locked"}
            report, changes = plan(conn, lock=not dry_run)
            report.update(dry_run=dry_run, updated=0)
            if dry_run:
                return report
            if report["plan_sha256"] != plan_sha256 or len(changes) > at_most:
                return report | {"status": "plan_changed"}
            if changes:
                # The SELECTs above can wait for a later lock. Claims without
                # a foreign key to the fixture may arrive during that wait.
                # Read them again with a fresh snapshot after *all* row locks.
                checked, _ = plan(conn, lock=False)
                if checked["plan_sha256"] != plan_sha256:
                    return checked | {"status": "plan_changed", "dry_run": False, "updated": 0}
                apply(conn, changes)
            return report | {"updated": len(changes)}
    except psycopg.errors.LockNotAvailable:
        return {"status": "locked"}
