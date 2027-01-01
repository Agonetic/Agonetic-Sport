"""Published decisions for International Results fixtures with a final score but no period report."""

from datetime import date
from functools import cache
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

import psycopg

from . import SourceError
from ..period_scores import SCORE_FIELDS, consistent
from ..store import Store


_BOOK = Path(__file__).with_name("data") / "reviewed_international_decisions.json"
_PROOF = "dedd7033166682f2d625ee0eebb656e0fd54bd8907856a780b71b6907b6da480"
_PROVIDER = "international_results"
_FIELDS = SCORE_FIELDS[:2] + SCORE_FIELDS[4:]
_EMPTY = (None, None)


@cache
def _ledger():
    raw = _BOOK.read_bytes()
    if hashlib.sha256(raw).hexdigest() != _PROOF:
        raise ValueError("Unreviewed international decisions")
    return json.loads(raw)


@cache
def reports():
    from ..panna.reviewed_results import _line, _reachable_kicks, _reference

    book = {}
    for report in _ledger():
        key = report["key"]
        day, home, away = key.split("|")
        date.fromisoformat(day)
        before, *_ = _line([report["before"], None, None, None])
        final, regular, extra, kicks = _line(report["result"])
        refs = report["sources"]
        if (key in book or not home or not away or home == away or not report["cup"].startswith("nations-results:")
                or not refs or not all(_reference(url) for url in refs)
                or regular == _EMPTY or extra == kicks == _EMPTY
                or not consistent((*final, *_EMPTY, *regular, *extra, *kicks))
                or extra == _EMPTY and regular != final
                or kicks != _EMPTY and not _reachable_kicks(kicks)):
            raise ValueError("Invalid international report")
        if before != final and (not report.get("ruling") or len({urlsplit(s).hostname for s in refs}) < 2):
            raise ValueError("A changed final needs an independent ruling")
        book[key] = (report["cup"], report["round"], (*before, *(_EMPTY * 3)), (*final, *regular, *extra, *kicks))
    return book


@cache
def _shared():
    from ..panna import reviewed_results

    book = {}
    for item in reviewed_results.reports().values():
        if key := item.get("international_key"):
            if key in book or key in reports() or not item["cup"].startswith("nations-results:"):
                raise ValueError("Ambiguous shared result")
            book[key] = item
    return book


def _preserve_shared(conn, edition, before, rows, season_id):
    """A results-only feed must not remove verified detail from an Opta-owned fixture."""
    from ..panna import reviewed_results
    from ..panna.reviewed_own_goals import confirmed_owners

    pairs = {k: row for k, row in rows if k in _shared() and k in before and before[k]["source"] == "opta"}
    if not pairs:
        return
    book = {_shared()[k]["match"]: _shared()[k] for k in pairs}
    checks, held, absent = reviewed_results._plan(conn, book, lock=False)
    if held or absent or len(checks) != len(pairs):
        raise SourceError("PERIODS_CONFLICT", min(pairs))
    confirmed = {item.key: item for item in checks}
    keys = {("team", team) for key in pairs for team in key.split("|")[1:]} | {("match", key) for key in pairs}
    owners = confirmed_owners(conn, keys, provider=_PROVIDER)
    for key, row in pairs.items():
        old, item = before[key], _shared()[key]
        day, home, away = key.split("|")
        proof = confirmed[item["match"]]
        scores = tuple(n for pair in item["result"] for n in pair)
        incoming = tuple(row[name] for name in _FIELDS)
        if (item["cup"] != edition or row["round"] != item["international_round"] or row["status"] != "finished"
                or (row["date"], row["home"], row["away"], row["home_key"], row["away_key"]) != (day, home, away, home, away)
                or (old["match_date"], old["home_team_name"], old["away_team_name"]) != (item["date"], home, away)
                or (proof.mid, proof.home, proof.away, proof.sid, proof.edition) !=
                   (old["id"], old["home_team_id"], old["away_team_id"], season_id, old["competition_season_id"])
                or (owners.get(("match", key)), owners.get(("team", home)), owners.get(("team", away))) !=
                   (proof.mid, proof.home, proof.away)
                or set(map(tuple, old["keys"])) != {tuple(c[:3]) for c in proof.sheet["international_claims"][1]}
                or proof.before != item["result"] or proof.computed is not None
                or tuple(old[name] for name in _FIELDS) != scores
                or incoming[:2] != scores[:2]
                or any(n is not None and n != want for n, want in zip(incoming[2:], scores[2:]))):
            raise SourceError("PERIODS_CONFLICT", key)
        # Leave every field derived from the exact owner intact. Other fixture
        # changes still go through the ordinary shared-match protection.
        row.update({name: old[name] for name in SCORE_FIELDS})
        row.update(date=old["match_date"], source_date=day, home_existing_id=proof.home, away_existing_id=proof.away,
                   is_neutral=old["is_neutral"])


def check_source(edition, matches, rows):
    """Check the parts discarded by namespace stripping, projection and deduplication."""
    seen = set()
    _, competition, season = edition.split(":")
    for raw, (key, _) in zip(matches, rows, strict=True):
        if key not in reports() and key not in _shared():
            continue
        if (key in seen or raw["key"] != f"{competition}:{key}" or raw.get("periods") is not None
                or raw.get("competition", competition) != competition or raw.get("season", season) != season):
            raise SourceError("PERIODS_CONFLICT", key)
        seen.add(key)


def preserve(conn, edition, before, rows, season_id, elsewhere):
    """Keep the original feed digest. Validate an amended feed before writing any of its rows."""
    book = reports()
    moved = elsewhere.keys() & (book.keys() | _shared().keys())
    if moved:
        raise SourceError("PERIODS_CONFLICT", min(moved))
    incoming_keys = {key for key, _ in rows if key in book and key not in before}
    if incoming_keys:
        _check_new_teams(conn, incoming_keys)
    owned = {key: book[key] for key, _ in rows if key in book and key in before}
    if owned:
        _, held, absent = _plan(conn, owned, True, before)
        if held or absent:
            raise SourceError("PERIODS_CONFLICT", min(held or owned))
    _preserve_shared(conn, edition, before, rows, season_id)
    for key, row in rows:
        if key not in book:
            continue
        cup, stage, original, result = book[key]
        day, home, away = key.split("|")
        old = before.get(key)
        incoming = tuple(row[name] for name in _FIELDS)
        if (cup != edition or row["status"] != "finished" or stage != row["round"] or row["group"] is not None
                or (row["date"], row["home"], row["away"], row["home_key"], row["away_key"]) != (day, home, away, home, away)
                or incoming[:2] not in (original[:2], result[:2])
                or any(n is not None and n != want for n, want in zip(incoming[2:], result[2:]))):
            raise SourceError("PERIODS_CONFLICT", key)
        if old is not None:
            if (old["season_id"] != season_id
                    or (old["match_date"], old["home_team_name"], old["away_team_name"]) != (day, home, away)):
                raise SourceError("PERIODS_CONFLICT", key)
            row.update(home_existing_id=old["home_team_id"], away_existing_id=old["away_team_id"])
            held = tuple(old[name] for name in _FIELDS)
            if held == original and incoming == original:
                # The bounded repair owns previously stored results, including the overturned award.
                continue
            if held != result:
                raise SourceError("PERIODS_CONFLICT", key)
        row.update(zip(_FIELDS, result))
    return incoming_keys


def _check_new_teams(conn, keys):
    """A first import may create a missing team, never revive an inactive provider id."""
    from ..panna.reviewed_own_goals import confirmed_owners

    teams = {team for key in keys for team in key.split("|")[1:]}
    registered = dict(conn.execute("""SELECT provider_key,entity_id FROM core.provider_ids
                  WHERE entity_type='team' AND provider='international_results' AND provider_key=ANY(%s)
                  ORDER BY provider_key FOR SHARE""", (sorted(teams),)))
    owners = confirmed_owners(conn, {("team", k) for k in registered}, provider=_PROVIDER)
    if any(owners.get(("team", k)) != ident for k, ident in registered.items()):
        raise SourceError("PERIODS_CONFLICT", min(keys))


def verify_new(conn, keys):
    if keys:
        changes, held, absent = _plan(conn, {key: reports()[key] for key in keys}, True)
        if changes or held or absent:
            raise SourceError("PERIODS_CONFLICT", min(keys))


_LOOKUP = """
SELECT p.provider_key,m.id,m.revision,m.season_id,m.competition_season_id,m.home_team_id,m.away_team_id,
       cs.cup_key,r.name,m.match_date::text,m.home_team_name,m.away_team_name,
       m.home_score,m.away_score,m.home_score_90,m.away_score_90,m.home_score_et,m.away_score_et,
       m.home_penalty_score,m.away_penalty_score,m.home_score_ht,m.away_score_ht,
       m.status<>'finished' OR m.source<>'international_results' OR m.date_unverified IS TRUE
       OR m.decided_on_penalties IS NOT NULL OR m.computed_extra_time IS NOT NULL OR m.computed_shootout IS NOT NULL
       OR m.archive_key IS NOT NULL OR m.group_name IS NOT NULL OR m.round_id IS DISTINCT FROM r.id
       OR EXISTS (SELECT FROM core.match_redirects x WHERE x.match_id=m.id OR x.old_match_id=m.id)
       OR EXISTS (SELECT FROM core.team_side_corrections x WHERE x.match_id=m.id)
       OR EXISTS (SELECT FROM core.match_score_selections x WHERE x.match_id=m.id)
       OR EXISTS (SELECT FROM core.archive_match_attestations x WHERE x.match_id=m.id)
       OR EXISTS (SELECT FROM ops.family_provenance x WHERE x.match_id=m.id AND x.provider<>m.source)
       OR EXISTS (SELECT FROM core.match_events x WHERE x.season_id=m.season_id AND x.match_id=m.id)
       OR EXISTS (SELECT FROM core.match_actions x WHERE x.season_id=m.season_id AND x.match_id=m.id)
       OR EXISTS (SELECT FROM core.shots x WHERE x.season_id=m.season_id AND x.match_id=m.id),
       m.xmin::text,p.xmin::text
FROM core.provider_ids p
JOIN core.matches m ON m.id=p.entity_id
JOIN core.competition_seasons cs ON cs.id=m.competition_season_id AND cs.season_id=m.season_id
LEFT JOIN core.rounds r ON r.competition_season_id=cs.id AND r.id=m.round_id
WHERE p.entity_type='match' AND p.provider='international_results' AND p.is_current AND p.provider_key=ANY(%s)
ORDER BY m.id
"""


def _credits_match(credits, result):
    if not credits:
        return True
    for i, side in enumerate(("home", "away")):
        times = [minute for team, minute, _ in credits if team == side]
        # A late minute alone never proves extra time. An early goal, however,
        # must already be in the 90-minute score.
        if len(times) != result[i] or sum(t is not None and t <= 90 for t in times) > result[i + 2]:
            return False
    return True


def scorer_list_matches(key, rows):
    """Keep good scorer lists when a later file contradicts a reviewed period."""
    if key in reports():
        result = reports()[key][-1]
    elif key in _shared():
        result = tuple(n for pair in _shared()[key]["result"] for n in pair)
    else:
        return True
    return _credits_match([(row[0], row[2], None) for row in rows], result)


def _season(edition):
    from .cups import TOURNAMENTS, season_start, sporting_season
    _, competition, season = edition.split(":")
    return season_start(sporting_season(season, league_name=TOURNAMENTS.get(competition)))


def _archive_claims(conn, rows, lock):
    """Only allow the exact archived companion verified for the same day and teams."""
    from ..panna.reviewed_own_goals import confirmed_owners

    ids = [row[1] for row in rows]
    archive = {r["key"]: r["fbref"] for r in _ledger() if r.get("fbref")}
    keys = sorted({archive[row[0]] for row in rows if row[0] in archive})
    registered = dict(conn.execute("""SELECT provider_key,entity_id FROM core.provider_ids
                  WHERE entity_type='match' AND provider='fbref' AND provider_key=ANY(%s)
                  ORDER BY provider_key""" + (" FOR SHARE" if lock else ""), (keys,))) if keys else {}
    owners = confirmed_owners(conn, {("match", k) for k in registered}, provider="fbref")
    receipts = {mid: [] for mid in ids}
    for mid, provider, key, current, version in conn.execute(
            """SELECT entity_id,provider::text,provider_key,is_current,xmin::text
               FROM core.provider_ids WHERE entity_type='match' AND entity_id=ANY(%s)
               ORDER BY entity_id,provider,provider_key""" + (" FOR SHARE" if lock else ""), (ids,)):
        receipts[mid].append((provider, key, current, version))
    accepted = {}
    for key, mid, *_ in rows:
        expected = {(_PROVIDER, key, True)}
        if key in archive and archive[key] in registered:
            if owners.get(("match", archive[key])) != mid or registered[archive[key]] != mid:
                continue
            expected.add(("fbref", archive[key], True))
        if {item[:3] for item in receipts[mid]} == expected:
            accepted[mid] = receipts[mid]
    return accepted


def _plan(conn, book, lock, expected=None, observed=None):
    from ..panna.reviewed_own_goals import confirmed_owners

    if lock:
        # A provider may have committed another claim while we waited. Check
        # it with a fresh statement, once every parent has been locked.
        conn.execute("""SELECT m.id FROM core.provider_ids p JOIN core.matches m ON m.id=p.entity_id
                        JOIN core.competition_seasons cs ON cs.id=m.competition_season_id
                        WHERE p.entity_type='match' AND p.provider='international_results' AND p.is_current
                         AND p.provider_key=ANY(%s) ORDER BY m.id FOR UPDATE OF m FOR SHARE OF p,cs""",
                     (sorted(book),))
    rows = conn.execute(_LOOKUP, (sorted(book),)).fetchall()
    ids = [row[1] for row in rows]
    claims = _archive_claims(conn, rows, lock)
    clubs = {team for row in rows for team in row[5:7] if team is not None}
    if lock and clubs:
        conn.execute("""SELECT entity_id FROM core.provider_ids WHERE provider='international_results'
                        AND entity_type='team' AND entity_id=ANY(%s) ORDER BY entity_id,provider_key FOR SHARE""",
                     (sorted(clubs),))
    keys = {("team", team) for key in book for team in key.split("|")[1:]} | {("match", key) for key in book}
    owners = confirmed_owners(conn, keys, provider=_PROVIDER)
    goals = {}
    if ids:
        for mid, side, minute, version in conn.execute(
                """SELECT match_id,side::text,minute,xmin::text FROM core.international_goals
                   WHERE match_id=ANY(%s) ORDER BY match_id,position""" + (" FOR SHARE" if lock else ""), (ids,)):
            goals.setdefault(mid, []).append((side, minute, version))
    changes, held = [], {}
    for row in rows:
        key, mid, rev, sid, eid, home, away = row[:7]
        edition, stage, original, result = book[key]
        day, h, a = key.split("|")
        earlier, half, protected = row[12:20], row[20:22], row[22]
        credits = goals.get(mid, [])
        old = expected[key] if expected is not None else None
        if (protected or home == away or home is None or away is None or row[7:12] != (edition, stage, day, h, a)
                or mid not in claims or sid != _season(edition)
                or old is not None and set(map(tuple, old["keys"])) != {item[:3] for item in claims[mid]}
                or old is not None and (mid, eid, home, away, row[23]) !=
                   (old["id"], old["competition_season_id"], old["home_team_id"], old["away_team_id"], old["row_version"])
                or (owners.get(("match", key)), owners.get(("team", h)), owners.get(("team", a))) != (mid, home, away)):
            held[key] = "fixture"
        elif earlier not in (original, result) or half != _EMPTY or not _credits_match(credits, result):
            held[key] = "score"
        elif earlier != result:
            changes.append((key, mid, rev, sid, eid, home, away, (row[23:], claims[mid]), credits, result))
        elif observed is not None:
            observed[key] = (mid, rev, sid, eid, home, away, row[24], claims[mid], credits)
    return changes, held, len(book) - len(rows)


def repair(conn, *, dry_run, at_most, plan_sha256, key=None):
    report = dict(status="ok", dry_run=dry_run, matches=0, updated=0)
    try:
        book = reports()
    except (ValueError, KeyError, TypeError, AttributeError, OSError):
        return report | {"status": "invalid_evidence"}
    if key is not None:
        if key not in book:
            return report | {"status": "not_found"}
        book = {key: book[key]}
    if (dry_run and (at_most is not None or plan_sha256 is not None)
            or not dry_run and (at_most is None or not 1 <= at_most <= len(book)
                                or not re.fullmatch("[a-f0-9]{64}", plan_sha256 or ""))):
        return report | {"status": "invalid_scope"}
    with conn.transaction():
        conn.execute("SET LOCAL lock_timeout='3s'")
        for name in ["vega_v2_panna_sync", "nations-results:goalscorers", *sorted({r[0] for r in book.values()})]:
            if not conn.execute("SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0))", (name,)).fetchone()[0]:
                return report | {"status": "busy"}
        changes, held, absent = _plan(conn, book, not dry_run)
        receipt = json.dumps([_PROOF, key, changes, held, absent], sort_keys=True, allow_nan=False).encode()
        report.update(matches=len(changes), held=held, absent=absent, plan=hashlib.sha256(receipt).hexdigest(),
                      finals=sum(book[x[0]][2][:2] != x[-1][:2] for x in changes),
                      extra_time=sum(x[-1][4] is not None for x in changes),
                      shootouts=sum(x[-1][6] is not None for x in changes))
        if dry_run:
            return report
        if len(changes) > at_most:
            return report | {"status": "over_limit"}
        if not changes or report["plan"] != plan_sha256:
            return report | {"status": "changed"}
        store = Store(conn)
        for _, mid, revision, sid, eid, home, away, _, _, result in changes:
            written = conn.execute(
                """UPDATE core.matches SET home_score=%s,away_score=%s,home_score_90=%s,away_score_90=%s,
                   home_score_et=%s,away_score_et=%s,home_penalty_score=%s,away_penalty_score=%s,
                   revision=revision+1,updated_at=now() WHERE id=%s AND season_id=%s AND revision=%s""",
                (*result, mid, sid, revision))
            if written.rowcount != 1:
                raise RuntimeError("The reviewed international result changed")
            store._dirty(mid, eid, [(None, home), (None, away)], edition_wide=False)
        conn.execute("UPDATE core.competition_seasons SET cup_updated_at=now() WHERE id=ANY(%s)",
                     (sorted({x[4] for x in changes}),))
        store._flush_dirty_scopes()
        store._flush_versions()
        expected = {k: (mid, rev + 1, sid, eid, home, away, versions[0][1], versions[1], goals)
                    for k, mid, rev, sid, eid, home, away, versions, goals, _ in changes}
        observed = {}
        _plan(conn, {k: book[k] for k in expected}, False, observed=observed)
        if expected != observed:
            raise psycopg.Rollback()
        return report | {"updated": len(changes)}
    return report | {"status": "changed"}
