"""One reviewed World Club Ratings season that inherited a foreign edition.

The original team links must never be renamed or moved. Use the already
registered Austrian clubs and the native goal-group keys. The only new
fixture is the one the original partial name match had consumed.
"""

from collections import defaultdict
from functools import cache
import hashlib
import json
from typing import NamedTuple

from . import archive_sides as sides


BOOK = sides.BOOK.with_name("reviewed_archive_austria.json")
_PROOF = "5622d4069fb91163305970e2812350b7da8db3a304e23a1960193704f05fec95"
_SEASON = "2003/2004"
_GERMAN = "engsoccerdata/germany2/2/2003"
_ORIGIN = "r:" + _GERMAN + ":37"
_EDITION = "g:aut-bundesliga"
_NEW = _EDITION + ":2003-09-13:881"
_FEED = "aut-bundesliga.csv.gz"
_DE = dict(id=_GERMAN, name="Allemagne · Division 2 · 2", country="Allemagne")
_AT = dict(id=_EDITION, name="Bundesliga", country="Autriche")


class Unverified(ValueError):
    """The reviewed source, calendar, owners or stored facts changed."""


class Fixture(NamedTuple):
    mid: int | None
    key: str
    home: str
    away: str
    goals: list

    @property
    def date(self):
        return self.key.split(":")[2]

    @property
    def score(self):
        away = sum(g[-1] for g in self.goals)
        return [len(self.goals) - away, away]

    def timeline(self):
        score = [0, 0]
        for line, minute, player, side in self.goals:
            score[side] += 1
            yield dict(date=self.date, match=f"{self.home} vs. {self.away} {self.score[0]}:{self.score[1]}",
                       team=(self.home, self.away)[side], minute=minute, player=player, score=list(score),
                       sourceSeason="2003-2004", sourceFile=_FEED, sourceRow=line, side=("home", "away")[side])


@cache
def _book():
    raw = BOOK.read_bytes()
    if hashlib.sha256(raw).hexdigest() != _PROOF:
        raise Unverified("unreviewed archive season")
    data = json.loads(raw)
    fixtures = {item[1]: Fixture(*item) for item in data["fixtures"]}
    if (len(fixtures) != 163 or {f.key for f in fixtures.values() if f.mid is None} != {_NEW}
            or len({f.mid for f in fixtures.values()}) != len(fixtures)
            or len({g[0] for f in fixtures.values() for g in f.goals}) != 481):
        raise Unverified("incomplete archive proof")
    return fixtures, data["clubs"]


def _appearance(m):
    return (m["key"] == _ORIGIN or m["key"].startswith(_EDITION + ":") or m["competitionId"] == _EDITION
            or any(g.get("sourceFile") == _FEED for g in m.get("goals") or ()))


def _records(matches, original):
    fixtures, _ = _book()
    records = [m for m in matches if _appearance(m)]
    rows = {m["key"]: m for m in records}
    expected = {_ORIGIN, *fixtures}
    if original:
        expected.remove(_NEW)
    if len(records) != len(expected) or rows.keys() != expected:
        raise Unverified("incomplete Austrian archive season")
    for key, row in rows.items():
        german = key == _ORIGIN
        competition = _DE if german or original else _AT
        if german:
            day, home, away, score = "2003-09-12", "Wacker Burghausen", "Rot Weiss Ahlen", [0, 1]
            goals = list(fixtures[_NEW].timeline()) if original else None
            source = dict(status=None, ft=score, et=None, p=None, neutral=False, nonmatch=None)
        else:
            f = fixtures[key]
            day, home, away, score = f.date, f.home, f.away, f.score
            goals, source = list(f.timeline()), None
        if row != dict(key=key, competitionId=competition["id"], competition=competition["name"],
                       country=competition["country"], date=day, dateNote=False, round="", team1=home,
                       team2=away, score=score, notes=[], goals=goals, source=source):
            raise Unverified("archive evidence changed for " + key)
    return rows


def project(data):
    """Fail closed for any country transfer. Only the complete reviewed
    cohort can be detached, using the goal reader's own keys and order."""
    native = data.get("detached")
    if not native:
        if data.get("season") == _SEASON and any(_appearance(m) for m in data["matches"]):
            _records(data["matches"], False)
        return data
    fixtures, _ = _book()
    groups = sorted([k, [g[0] for g in f.goals]] for k, f in fixtures.items())
    if (data["season"] != _SEASON or native["competitions"] != [_AT]
            or sorted(native["groups"]) != groups or _DE not in data["competitions"]
            or any(c["id"] == _EDITION for c in data["competitions"])):
        raise Unverified("goal-only archive groups inherited a different country")
    rows = _records(data["matches"], True)
    source = rows[_ORIGIN]
    restored = fixtures[_NEW]
    new = dict(source, key=_NEW, date=restored.date, team1=restored.home, team2=restored.away, source=None)
    source["goals"] = None
    for m in [new, *(rows[key] for key in fixtures if key != _NEW)]:
        m.update(competitionId=_EDITION, competition=_AT["name"], country=_AT["country"])
    # The legacy ordering is descending date, then archive key. Insert
    # immediately after the preceding native group; never resort unrelated rows.
    anchor = _EDITION + ":2003-09-13:880"
    pos = next(i for i, m in enumerate(data["matches"]) if m["key"] == anchor)
    data["matches"].insert(pos + 1, new)
    data["competitions"].append(dict(_AT))
    del data["detached"]
    return data


_DE_MATCH = 594496
_ANCHOR = 594366
_NEIGHBOURS = {594367 + i: f"g:cze-1-fotbalova-liga:2003-09-13:{3581+i}" for i in range(6)}
_LIMIT = 170  # 162 corrected + German source + Austrian destination + 6 positions


@cache
def protected_keys():
    return frozenset({_ORIGIN, *_book()[0]})


def _require(condition, reason):
    if not condition:
        raise Unverified(reason)


def _identities(read, clubs):
    """Both the erroneous and intended aliases must still have their sealed owners."""
    from .archive_club_proof import _REGISTRY

    teams = {sides._alias("Allemagne", name): (tid, name)
             for tid, name in ((10299, "Wacker Burghausen"), (9867, "Rot Weiss Ahlen"))}
    for name, (old, new, actual) in clubs.items():
        teams[sides._alias("Allemagne", name)] = (old, name)
        teams[sides._alias("Autriche", name)] = (new, actual)
    ids = sorted(tid for tid, _ in teams.values())
    links = read(sides._LINKS, (ids,), " FOR SHARE OF p,t")
    _require({k: (tid, name) for k, tid, active, name, provider, _, _, blocked in links
              if provider == "vega" and active and not blocked and k in teams} == teams, "team_owner")
    competitions = {"archive:engsoccerdata/germany2/2": (217, _DE["name"]), "archive:" + _EDITION: (225, _AT["name"])}
    registered = read("""
        SELECT p.provider_key,p.entity_id,c.name,p.xmin::text,c.xmin::text
        FROM core.provider_ids p JOIN core.competitions c ON c.id=p.entity_id
        WHERE p.entity_type='competition' AND p.provider='vega' AND p.is_current
          AND p.provider_key=ANY(%s::text[])
          AND NOT EXISTS (SELECT 1 FROM ops.identity_blocked_entities b
                          WHERE b.entity_type='competition' AND b.entity_id=p.entity_id)
        ORDER BY p.provider_key""", (sorted(competitions),), " FOR SHARE OF p,c")
    _require({k: (tid, name) for k, tid, name, *_ in registered} == competitions, "competition_owner")
    for kind, aliases in (("team", teams), ("competition", competitions)):
        keys = sorted(aliases)
        registry = read(_REGISTRY.replace("'team'", f"'{kind}'"), (["vega"] * len(keys), keys))
        expected = [("vega", k, aliases[k][0], True, False, None, None, False, None) for k in keys]
        _require(sorted(registry) == expected, "identity_proof")


def _editions(read):
    rows = read("""
        SELECT id,competition_id,archive_key,archive_name,archive_country,native_label,archive_position,xmin::text,
               is_current IS NOT NULL OR start_date IS NOT NULL OR end_date IS NOT NULL
        FROM core.competition_seasons WHERE season_id=2003 AND (archive_key IS NOT NULL OR competition_id IN (217,225))
        ORDER BY id""", (), " FOR SHARE")
    german = [r for r in rows if r[1] == 217 or r[2] == _GERMAN]
    _require(len(german) == 1 and german[0][:6] == (3150, 217, _GERMAN, _DE["name"], "Allemagne", _SEASON)
             and not german[0][-1], "german_edition")
    austrian = [r for r in rows if r[1] == 225 or r[2] == _EDITION]
    positions = [r[6] for r in rows if r[6] is not None]
    if not austrian:
        _require(max(positions, default=-1) == 27 and len(positions) == len(set(positions)), "edition_order")
        return None
    _require(len(austrian) == 1 and austrian[0][1:6] == (225, _EDITION, _AT["name"], "Autriche", _SEASON)
             and not austrian[0][-1], "austrian_edition")
    return austrian[0][0]


def _occupancy(read, eid, fixtures, clubs):
    """Check all uses of the old profiles, and all Austrian claims in this season."""
    old, active = (sorted(c[i] for c in clubs.values()) for i in (0, 1))
    original = sorted(f.mid for f in fixtures.values() if f.mid is not None)
    used = read("""
        SELECT m.id FROM unnest(%s::int[]) AS t(id) JOIN core.matches m ON
           m.home_team_id=t.id OR m.away_team_id=t.id ORDER BY m.id""", (old,))
    _require([r[0] for r in used] == ([] if eid else sorted(original * 2)), "legacy_team_usage")
    destination = fixtures[_NEW]
    names = [destination.home, destination.away]
    matches = read("""
        SELECT id,archive_key FROM core.matches WHERE season_id=2003
          AND (home_team_id=ANY(%s::int[]) OR away_team_id=ANY(%s::int[])
               OR (match_date=%s AND (home_team_name=ANY(%s::text[]) OR away_team_name=ANY(%s::text[])))
               OR archive_key LIKE 'g:aut-bundesliga:%%' OR competition_season_id=%s)
        ORDER BY id""", (active, active, destination.date, names, names, eid))
    targets = [m for m, k in matches if k == _NEW]
    _require(len(targets) == int(eid is not None), "destination")
    target = targets[0] if targets else None
    _require(matches == sorted((f.mid or target, f.key) for f in fixtures.values() if f.mid or target),
             "other_claim")
    return target


def _positions(read, target, anchor):
    # The complete native replay places the restored group between the last
    # Austrian match and the six Czech games. The following slot was vacant.
    _require(anchor is not None, "neighbour_order")
    start = anchor if target else 6413
    window = read("""
        SELECT id,archive_key,archive_position,match_date::text,competition_season_id,revision,xmin::text
        FROM core.matches WHERE season_id=2003 AND archive_position BETWEEN %s AND %s
        ORDER BY archive_position,id""", (start, start + 7), " FOR UPDATE")
    expected = [_ANCHOR, *([target] if target else []), *_NEIGHBOURS]
    _require([r[0] for r in window] == expected and [r[2] for r in window] == list(range(start, start + len(expected))),
             "neighbour_order")
    for mid, key, _, day, eid, revision, _ in window[-6:]:
        _require((key, day, eid, revision) == (_NEIGHBOURS[mid], "2003-09-13", 3177, 1), "neighbour_changed")


def _unencumbered(read, mids):
    from .archive_club_proof import _OTHER

    _require(not read("""
        SELECT entity_id FROM ops.identity_blocked_entities WHERE entity_type='match' AND entity_id=ANY(%s::int[])
        UNION ALL SELECT id FROM ops.archive_removals WHERE (kind='match' AND id=ANY(%s::int[]))
           OR (season_id=2003 AND archive_key=ANY(%s::text[]))
        UNION ALL SELECT match_id FROM core.archive_match_attestations
           WHERE season_id=2003 AND former_key=ANY(%s::text[])""",
        (mids, mids, sorted([*protected_keys(), _EDITION, _GERMAN]), sorted(protected_keys()))), "reserved")
    _require(not read(_OTHER, {"sid": 2003, "mids": mids}) and not read("""
        SELECT m.mid FROM unnest(%s::int[]) m(mid)
        WHERE (SELECT true FROM core.match_h2h_meetings WHERE season_id=2003 AND match_id=m.mid LIMIT 1)
           OR (SELECT true FROM core.understat_match_stats WHERE season_id=2003 AND match_id=m.mid LIMIT 1)
           OR (SELECT true FROM core.international_goals WHERE match_id=m.mid LIMIT 1)
           OR (SELECT true FROM core.match_ties WHERE match_id=m.mid LIMIT 1)""", (mids,)), "modern_facts")


def _verify(read):
    from .archive_decisions import _CONTEXT

    fixtures, clubs = _book()
    _identities(read, clubs)
    eid = _editions(read)
    target = _occupancy(read, eid, fixtures, clubs)
    expected = {f.mid or target: f for f in fixtures.values() if f.mid or target}
    mids = sorted([*expected, _DE_MATCH])
    rows = read(sides._SHEETS, (mids,), " FOR UPDATE OF m FOR SHARE OF cs")
    context = {m: rest for m, *rest in read(_CONTEXT, (mids,), " FOR SHARE OF h,a")}
    _require([r[0] for r in rows] == mids and set(mids) == context.keys(), "missing_match")
    _positions(read, target, context[_ANCHOR][2])
    _unencumbered(read, mids)
    events = defaultdict(list)
    for mid, *facts in read(sides._EVENTS, (2003, mids), " FOR UPDATE"):
        events[mid].append(tuple(facts[:-1]))
    for mid, sid, key, revision, edition, _, h, a, home, away, hs, aws, source, league, country, day, protected in rows:
        german = mid == _DE_MATCH
        f = fixtures[_NEW] if german else expected[mid]
        if german:
            names = ("Wacker Burghausen", "Rot Weiss Ahlen")
            ids = (10299, 9867)
        else:
            names = (f.home, f.away)
            ids = tuple(clubs[name][int(bool(eid))] for name in names)
        metadata = ((3150, "engsoccerdata", _GERMAN, "Allemagne") if german or not eid
                    else (eid, "worldclub", _EDITION, "Autriche"))
        _require(not protected and sid == 2003 and (edition, source, league, country) == metadata
                 and context[mid][0] == country and context[mid][1] is None and context[mid][2] is not None
                 and not context[mid][3] and revision == (2 if eid and mid != target else 1)
                 and (key, day) == ((_ORIGIN, "2003-09-12") if german else (f.key, f.date))
                 and (home, away) == names and (h, a) == ids and [hs, aws] == f.score, "fixture_changed")
        goals = []
        score = [0, 0]
        if not (german and target):
            for seq, (_, minute, player, side) in enumerate(f.goals):
                score[side] += 1
                goals.append((seq, minute, int(minute), None, player, *score, ids[side], False))
        _require(events[mid] == goals, "events_changed")
    return [] if target else [*mids, _NEW, *_NEIGHBOURS]


def _plan(conn, *, lock):
    facts = []

    def read(sql, params, clause=""):
        rows = conn.execute(sql + (clause if lock else ""), params).fetchall()
        facts.append(rows)
        return rows

    held = {}
    try:
        changes = _verify(read)
    except Unverified as error:
        held[str(error)] = 1
        changes = []
    return dict(status="ok", matches=len(changes), goals=481 if changes else 0,
                known=0 if held or changes else 164, held=held,
                targets_sha256=sides._digest([_PROOF, changes]),
                plan_sha256=sides._digest([_PROOF, changes, held, facts])), changes


def _apply(conn, changes):
    fixtures, clubs = _book()
    corrected = [(f.mid, clubs[f.home][1], clubs[f.away][1]) for f in fixtures.values() if f.mid]
    ids = sorted(m for m, _, _ in corrected)
    if changes != [*sorted([*ids, _DE_MATCH]), _NEW, *_NEIGHBOURS]:
        raise RuntimeError("archive targets changed")
    edition = conn.execute("""
        INSERT INTO core.competition_seasons(competition_id,season_id,native_label,archive_key,archive_name,
                                              archive_country,archive_position)
        VALUES(225,2003,%s,%s,%s,'Autriche',28) RETURNING id""", (_SEASON, _EDITION, _AT["name"])).fetchone()[0]
    conn.execute("""
        UPDATE core.matches SET archive_position=archive_position+1
        WHERE season_id=2003 AND id=ANY(%s::int[]) AND archive_position BETWEEN 6414 AND 6419""", (list(_NEIGHBOURS),))
    f = fixtures[_NEW]
    mid = conn.execute("""
        INSERT INTO core.matches(competition_season_id,season_id,archive_key,archive_position,source,status,
                                 match_date,home_team_id,away_team_id,home_team_name,away_team_name,home_score,away_score)
        VALUES(%s,2003,%s,6414,'worldclub','finished',%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (edition, f.key, f.date, clubs[f.home][1], clubs[f.away][1], f.home, f.away, *f.score)).fetchone()[0]
    conn.execute("""
        UPDATE core.matches m SET competition_season_id=%s,source='worldclub',
               home_team_id=v.h,away_team_id=v.a,revision=m.revision+1,updated_at=now()
        FROM unnest(%s::int[],%s::int[],%s::int[]) v(mid,h,a)
        WHERE m.id=ANY(%s::int[]) AND m.id=v.mid AND m.season_id=2003 AND m.competition_season_id=3150""",
        (edition, *map(list, zip(*corrected)), ids))
    conn.execute("""
        UPDATE core.match_events e SET team_id=v.team
        FROM unnest(%s::int[],%s::int[]) v(old,team)
        WHERE e.season_id=2003 AND e.match_id=ANY(%s::int[]) AND e.team_id=v.old AND e.event_type='goal'""",
        ([r[0] for r in clubs.values()], [r[1] for r in clubs.values()], ids))
    conn.execute("""
        UPDATE core.match_events SET match_id=%s,team_id=%s
        WHERE season_id=2003 AND match_id=%s AND seq=0 AND event_type='goal' AND team_id=9867""",
        (mid, clubs[f.away][1], _DE_MATCH))
    conn.execute("UPDATE core.matches SET revision=revision+1,updated_at=now() WHERE season_id=2003 AND id=%s", (_DE_MATCH,))
    # Re-read all identities, neighbouring positions, results and every goal
    # before publication. A partial write aborts this entire transaction.
    if _plan(conn, lock=False)[0]["known"] != 164:
        raise RuntimeError("archive postcondition failed")
    conn.execute("""
        INSERT INTO ops.resource_versions(resource_kind,resource_id) VALUES('archive_season',2003)
        ON CONFLICT (resource_kind,resource_id) DO UPDATE SET
          version=ops.resource_versions.version+1,updated_at=now()""")


def repair(conn, *, dry_run=False, at_most=None, plan_sha256=None):
    return sides._repair(conn, _plan, _LIMIT, dry_run=dry_run, at_most=at_most, plan_sha256=plan_sha256, apply=_apply)


def _clean_import(conn, rows, present, write):
    """The ordinary importer can also start from an empty database. It allocates
    its own IDs, but it may never reinterpret or overwrite a legacy sheet."""
    from .archive_club_proof import _REGISTRY

    fixtures, clubs = _book()
    old = [sides._alias("Allemagne", name) for name in clubs]
    _require(not conn.execute("""
        SELECT 1 FROM core.provider_ids WHERE entity_type='team' AND provider='vega' AND provider_key=ANY(%s::text[])
        UNION ALL SELECT 1 FROM ops.identity_baseline_keys
            WHERE entity_type='team' AND provider='vega' AND provider_key=ANY(%s::text[])
        UNION ALL SELECT 1 FROM core.matches WHERE season_id=2003 AND id=ANY(%s::int[])
            AND archive_key=ANY(%s::text[]) LIMIT 1""",
        (old, old, [_DE_MATCH, *(f.mid for f in fixtures.values() if f.mid)], sorted(rows))).fetchone(),
        "reviewed Austrian season requires an intact repair")

    def owners(kind, names):
        keys = sorted(names)
        links = conn.execute("""
            SELECT p.provider_key,p.entity_id,k.is_current AND NOT k.withheld AND NOT k.redirected,
                   CASE WHEN p.entity_type='team' THEN t.name ELSE c.name END
            FROM core.provider_ids p JOIN ops.identity_live_keys k USING(entity_type,provider,provider_key,entity_id)
            LEFT JOIN core.teams t ON p.entity_type='team' AND t.id=p.entity_id
            LEFT JOIN core.competitions c ON p.entity_type='competition' AND c.id=p.entity_id
            WHERE p.entity_type=%s AND p.provider='vega' AND p.provider_key=ANY(%s::text[])
            ORDER BY p.provider_key""" + (" FOR SHARE OF p" if write else ""), (kind, keys)).fetchall()
        found = {k: owner for k, owner, current, name in links if current and name in names[k]}
        _require(len(set(found.values())) == len(links) and (not present or found.keys() == names.keys()),
                 "unverified archive owner")
        registry = conn.execute(_REGISTRY.replace("'team'", f"'{kind}'"), (["vega"] * len(keys), keys))
        for _, key, owner, current, correction, _, _, blocked, linked in registry:
            _require(not correction and not blocked and linked is None
                     and (owner is None or current and owner == found.get(key)), "disputed archive owner")
        return found

    labels = {sides._alias("Autriche", name): (name, value[2]) for name, value in clubs.items()}
    for name in ("Wacker Burghausen", "Rot Weiss Ahlen"):
        labels[sides._alias("Allemagne", name)] = (name,)
    teams = owners("team", labels)
    comps = owners("competition", {"archive:" + _EDITION: (_AT["name"],),
                                    "archive:engsoccerdata/germany2/2": (_DE["name"],)})
    if present:
        stored = conn.execute("""
            SELECT m.archive_key,m.home_team_id,m.away_team_id,cs.competition_id,cs.archive_key,
                   cs.archive_name,cs.archive_country,m.revision
            FROM core.matches m JOIN core.competition_seasons cs ON cs.id=m.competition_season_id
            WHERE m.season_id=2003 AND (m.archive_key=%s OR m.archive_key LIKE 'g:aut-bundesliga:%%')
            ORDER BY m.id""" + (" FOR UPDATE OF m FOR SHARE OF cs" if write else ""), (_ORIGIN,)).fetchall()
        _require({r[0] for r in stored} == rows.keys(), "partial archive rebuild")
        for key, *facts in stored:
            row = rows[key]
            comp = "archive:engsoccerdata/germany2/2" if key == _ORIGIN else "archive:" + _EDITION
            ids = [teams[sides._alias(row["country"], row[side])] for side in ("team1", "team2")]
            _require(facts == [*ids, comps[comp], row["competitionId"], row["competition"], row["country"], 1],
                     "different archive owner")


def check_replay(conn, label, competitions, matches, write):
    if label != _SEASON:
        return
    present = conn.execute("""
        SELECT 1 FROM core.matches WHERE season_id=2003
          AND (archive_key=%s OR archive_key LIKE 'g:aut-bundesliga:%%') LIMIT 1""", (_ORIGIN,)).fetchone()
    if not present and not any(_appearance(m) for m in matches):
        return
    rows = _records(matches, False)
    _require([c for c in competitions if c["id"] in (_GERMAN, _EDITION)] == [_DE, _AT],
             "unverified competition")
    _require(list(rows) == sorted(rows, key=lambda k: (-int(rows[k]["date"].replace("-", "")), k)),
             "unverified fixture order")
    if present and _plan(conn, lock=write)[0]["known"] == 164:
        keys = [m["key"] for m in matches]
        pos = keys.index(_NEW)
        _require(keys[pos-1:pos+7] == [_EDITION + ":2003-09-13:880", _NEW, *_NEIGHBOURS.values()],
                 "unverified neighbour order")
    else:
        _clean_import(conn, rows, present, write)
