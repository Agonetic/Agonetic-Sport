"""Reconcile reviewed historical match reports with the original 90-minute result.

A report is a dated assertion about one fixture, not a way to resolve an identity.
An import with incomplete events must not undo the decision. A changed fixture,
new 90-minute result or adjudication is outside its scope.
"""

from collections import Counter, defaultdict
from datetime import date
from functools import cache
import hashlib
import json
from pathlib import Path
import re
from typing import NamedTuple
from urllib.parse import urlsplit

import psycopg

from . import cup_overlap, halves
from .reviewed_own_goals import confirmed_owners
from ..period_scores import consistent
from ..sources.historical_league_results import _confirmed_clubs
from ..store import Store

_SOURCE = Path(__file__).parent.parent / "sources/data/reviewed_cup_results.json"
_NONE = (None, None)


def _line(parts):
    if len(parts) != 4 or parts[0] is None:
        raise ValueError("Incomplete result")
    pairs = []
    for value in parts:
        if value is not None and not re.fullmatch(r"\d{1,2}-\d{1,2}", value):
            raise ValueError("Invalid pair")
        pairs.append(_NONE if value is None else tuple(map(int, value.split("-"))))
    return tuple(pairs)


def _reference(url):
    source = urlsplit(url)
    return (source.scheme in ("https", "http") and source.hostname and source.username is None
            and source.path.strip("/") and not any(c.isspace() for c in url))


def _reachable_kicks(pair):
    loser, winner = sorted(pair)
    # A five-kick series cannot finish more than three apart. At 5–2 it
    # would already have ended at 4–2. Sudden death is decided by one.
    if winner > 5:
        return winner - loser == 1
    return 0 < winner - loser <= min(3, 7 - winner)


def _correction(r):
    final, regular, extra, penalties = r["result"]
    original, at_90, after, kicks = r["before"]
    if at_90 not in (_NONE, regular) or regular == _NONE:
        raise ValueError("A reviewed result must keep the original regular score")
    correction = None
    if after not in (_NONE, extra):
        if not after == original == at_90:
            raise ValueError("Cannot replace a distinct extra-time result")
        correction = "no_extra_time" if extra == _NONE else "extra_time"
    if kicks not in (_NONE, penalties):
        if penalties == _NONE or correction:
            raise ValueError("Cannot discard an existing shoot-out")
        correction = "shoot_out"
    if r.get("correction") != correction or (correction and len(set(r["sources"])) < 2):
        raise ValueError("An existing phase requires an explicit, corroborated correction")
    if "pitch" in r:
        # A second provider may corroborate the duration, never replace either score or a shoot-out.
        pitch = r["pitch"]
        if (not isinstance(pitch, dict) or set(pitch) != {"match", "competition", "clubs"}
                or not re.fullmatch(r"m_[A-Za-z0-9]+", pitch["match"])
                or not re.fullmatch(r"l_[A-Za-z0-9]+", pitch["competition"])
                or not isinstance(pitch["clubs"], list) or len(pitch["clubs"]) != 2 or len(set(pitch["clubs"])) != 2
                or any(not re.fullmatch(r"t_[A-Za-z0-9]+", key) for key in pitch["clubs"])
                or any(r.get(field) for field in ("archive", "cup", "fixture"))
                or len({urlsplit(url).hostname for url in r["sources"]}) < 2
                or (original, at_90, kicks) != (final, regular, penalties)
                or not (after == _NONE and extra == final or
                        correction == "no_extra_time" and penalties == _NONE and after == regular == final)):
            raise ValueError("A shared sheet can only establish the duration of one identified fixture")


@cache
def reports():
    records = {}
    pitch_keys = set()
    regular_book = json.loads(_SOURCE.read_text())
    if any("overlap" in r for r in regular_book):
        raise ValueError("Cup overlaps require independently reviewed evidence")
    for r in [*regular_book, *cup_overlap.sheets()]:
        key = r["match"]
        if (key in records or not key or not r["sources"] or len(set(r["clubs"])) != 2 or len(r["clubs"]) != 2
                or not all(_reference(url) for url in r["sources"])):
            raise ValueError("Missing or repeated match evidence")
        date.fromisoformat(r["date"])
        r["before"], r["result"] = _line(r["before"]), _line(r["result"])
        final, regular, extra, penalties = r["result"]
        if (extra != _NONE and (final != extra or regular == _NONE or any(x < y for x, y in zip(extra, regular)))
                or extra == _NONE and regular not in (_NONE, final)
                or penalties != _NONE and not _reachable_kicks(penalties)
                or r["before"][0] not in (final, regular) or r["before"] == r["result"]):
            raise ValueError("Inconsistent match evidence")
        _correction(r)
        if "pitch" in r:
            if r["pitch"]["match"] in pitch_keys:
                raise ValueError("Two reports name the same Pitch fixture")
            pitch_keys.add(r["pitch"]["match"])
        records[key] = r
    return records


# Look up the provider key of the few matches whose result would change.
# The path used by every import never scans the catalogue against a whole season.
_LINKS = """
    FROM core.provider_ids o
    JOIN core.matches m ON m.id=o.entity_id
    JOIN core.competition_seasons cs ON cs.id=m.competition_season_id AND cs.season_id=m.season_id
    LEFT JOIN core.provider_ids comp ON comp.entity_type='competition' AND comp.provider='opta'
                                     AND comp.entity_id=cs.competition_id AND comp.is_current
    JOIN core.provider_ids h ON h.entity_type='team' AND h.provider='opta' AND h.entity_id=m.home_team_id AND h.is_current
    JOIN core.provider_ids a ON a.entity_type='team' AND a.provider='opta' AND a.entity_id=m.away_team_id AND a.is_current
    WHERE o.entity_type='match' AND o.provider='opta' AND o.is_current"""
_ANCHORS = """o.provider_key,m.id,m.season_id,m.match_date,h.provider_key,a.provider_key,
              cs.archive_key,cs.cup_key,m.archive_key,comp.provider_key"""
_PUBLISHED = _LINKS + """ AND o.entity_id=ANY(%s) AND m.computed_shootout IS NULL
                           AND m.status='finished' AND m.source='opta' AND m.date_unverified IS NOT TRUE"""
_KEEP = "SELECT " + _ANCHORS + _PUBLISHED
_APPLIED = "SELECT " + _ANCHORS + """,m.home_score,m.away_score,m.home_score_90,m.away_score_90,
    m.home_score_et,m.away_score_et,m.home_penalty_score,m.away_penalty_score""" + _PUBLISHED
_LOOKUP = "SELECT " + _ANCHORS + """,cs.competition_id,m.competition_season_id,m.home_team_id,m.away_team_id,
    m.status::text,m.source::text,m.revision,m.computed_shootout,m.home_score_ht,m.away_score_ht,m.decided_on_penalties,
    m.home_score,m.away_score,m.home_score_90,m.away_score_90,m.home_score_et,m.away_score_et,
    m.home_penalty_score,m.away_penalty_score,
    m.date_unverified IS TRUE OR EXISTS (SELECT 1 FROM core.archive_match_attestations x WHERE x.match_id=m.id)
      OR EXISTS (SELECT 1 FROM core.match_redirects x WHERE x.old_match_id=m.id)
      OR EXISTS (SELECT 1 FROM core.match_score_selections x WHERE x.match_id=m.id)
      OR EXISTS (SELECT 1 FROM core.team_side_corrections x WHERE x.match_id=m.id)
      OR EXISTS (SELECT 1 FROM core.teams t WHERE t.id IN (m.home_team_id,m.away_team_id) AND t.merged_into IS NOT NULL)
      OR EXISTS (SELECT 1 FROM ops.family_provenance f WHERE f.match_id=m.id AND f.family='summary' AND f.provider<>'opta'),
    EXISTS (SELECT 1 FROM core.provider_ids p WHERE p.entity_type='match' AND p.provider='pitchapi' AND p.entity_id=m.id)
    """ + _LINKS + " AND o.provider_key=ANY(%s) ORDER BY m.id"


def _same(r, row):
    # Separate archives and public cup editions have their own immutable namespace.
    # They do not necessarily share a competition id with the regular Opta schedule.
    return (r and row[2:9] == (r["season"], date.fromisoformat(r["date"]), *r["clubs"],
                               r.get("archive"), r.get("cup"), r.get("fixture"))
            and ((bool(r.get("archive") or r.get("cup")) and "overlap" not in r)
                 or row[9] == r["competition"]))


def reviewed_keys():
    """Include standalone match sheets on replay, never in the score repair's write scope."""
    from . import reviewed_clocks
    return reports().keys() | reviewed_clocks.sheets().keys()


def _published(conn, rows, stored=None):
    from . import reviewed_clocks
    book = reports()
    clocks = reviewed_clocks.sheets()
    accepted, shared = set(), {}
    for row in rows:
        sheet = book.get(row[0]) or clocks.get(row[0])
        if not _same(sheet, row):
            continue
        scores = stored[row[1]] if stored is not None else tuple(zip(row[10::2], row[11::2]))
        if sheet["result"] != scores:
            continue
        if "pitch" in sheet or "overlap" in sheet or "international_key" in sheet or "clocks" in sheet:
            shared[row[0]] = sheet
        else:
            accepted.add(row[1])
    if shared:
        # The exact fixture and undisputed owners must still agree on replay.
        accepted.update(c.mid for c in _plan(conn, shared, False)[0] if c.before == c.sheet["result"])
    return accepted


def protected(conn, stored):
    """Only keep the exact reviewed phases for the same two teams on the same day."""
    if not stored:
        return set()
    return _published(conn, conn.execute(_KEEP, (sorted(stored),)), stored)


def applied(conn, mids):
    """Return only exact current reviewed fixtures. The result alone is never a match."""
    if not mids:
        return set()
    return _published(conn, conn.execute(_APPLIED, (sorted(mids),)))


@cache
def _interruptions():
    return {r["pitch"]["match"]: r for r in reports().values()
            if "pitch" in r and r.get("correction") == "no_extra_time"}


def confirmed_interruption(conn, key, mid):
    """Keep the absence of a decider only while both providers still name this precise completed game."""
    sheet = _interruptions().get(key)
    if not sheet:
        return False
    changes, _, _ = _plan(conn, {sheet["match"]: sheet}, False)
    return any(c.mid == mid and c.before == sheet["result"] for c in changes)


class Change(NamedTuple):
    key: str
    mid: int
    sid: int
    edition: int
    home: int
    away: int
    revision: int
    computed: list | None
    half: tuple
    decider: bool | None
    before: tuple
    sheet: dict


def _shared_fixtures(conn, rows, book, lock):
    """Match both providers under the existing fixture locks. A historic link alone grants nothing."""
    claims, seasons = {}, defaultdict(list)
    for row in rows:
        key, mid, sid = row[:3]
        pitch = book[key].get("pitch")
        if not pitch:
            continue
        comp, _, home, away = row[10:14]
        claims[mid] = {("match", pitch["match"]): mid, ("competition", pitch["competition"]): comp,
                       ("team", pitch["clubs"][0]): home, ("team", pitch["clubs"][1]): away}
        seasons[sid].append(mid)
    if not claims:
        return {}
    keys = {k for links in claims.values() for k in links}
    if lock:
        conn.execute("""SELECT p.entity_id FROM unnest(%s::core.entity_type[], %s::text[]) k(entity_type,provider_key)
                        JOIN core.provider_ids p USING(entity_type,provider_key)
                        WHERE p.provider='pitchapi' ORDER BY p.entity_type,p.provider_key FOR SHARE OF p""",
                     tuple(map(list, zip(*sorted(keys)))))
    families = defaultdict(set)
    for mid, family in conn.execute(
        """SELECT match_id,family::text FROM ops.family_provenance WHERE match_id=ANY(%s) AND provider='opta'
           AND family IN ('summary','events','shots') ORDER BY match_id,family""" + (" FOR SHARE" if lock else ""),
        (sorted(claims),)):
        families[mid].add(family)
    periods = defaultdict(set)
    unconfirmed = set()
    for sid, mids in sorted(seasons.items()):
        # A conflicting period still blocks the decision. For an expected
        # period at least one action must survive the provider's review.
        for mid, period, played in conn.execute(
            f"""SELECT a.match_id,a.period_code,bool_or({halves.ACTIVE_ACTION})
                FROM core.match_actions a
                WHERE a.season_id=%s::smallint AND a.match_id=ANY(%s) AND a.period_code BETWEEN 1 AND 5
                GROUP BY a.match_id,a.period_code""", (sid, mids)):
            periods[mid].add(period)
            if not played:
                unconfirmed.add(mid)
    retired = defaultdict(list)
    for mid, old, result in conn.execute(
        """SELECT match_id,old_match_id,retired_result FROM core.match_redirects
           WHERE match_id=ANY(%s) ORDER BY match_id,old_match_id""" + (" FOR SHARE" if lock else ""),
        (sorted(claims),)):
        retired[mid].append((old, result))
    owners = confirmed_owners(conn, keys, provider="pitchapi")
    valid = {}
    for row in rows:
        key, mid, sid = row[:3]
        if mid not in claims:
            continue
        final, regular, extra, penalties = book[key]["result"]
        # A redirect alone cannot identify the leg or the score of the retired copy.
        # Its ordered record is captured by _execute_match_merges when both copies were played.
        anchor = [row[11], sid, book[key]["date"], row[12], row[13], "finished"]
        if any(not isinstance(result, list) or len(result) != 11 or result[:6] != anchor
               or tuple(result[6:8]) not in (regular, final) for old, result in retired[mid]):
            continue
        expected = {1, 2} if extra == _NONE else {1, 2, 3, 4}
        if penalties != _NONE:
            expected.add(5)
        if (mid not in unconfirmed and all(owners.get(k) == entity for k, entity in claims[mid].items())
                and families[mid] == {"summary", "events", "shots"} and periods[mid] == expected):
            valid[mid] = retired[mid]
    return valid


def _international_pairs(conn, rows, book, lock):
    """The results feed and the detailed sheet must still name the same fixture."""
    pairs = {r[1]: r for r in rows if "international_key" in book[r[0]]}
    if not pairs:
        return {}
    ids = sorted(pairs)
    if lock:
        # Acquire the parents before rereading every match key in a new statement.
        conn.execute("SELECT id FROM core.matches WHERE id=ANY(%s) ORDER BY id FOR UPDATE", (ids,))
    claims = defaultdict(list)
    for mid, provider, key, current, version in conn.execute(
            """SELECT entity_id,provider::text,provider_key,is_current,xmin::text FROM core.provider_ids
               WHERE entity_type='match' AND entity_id=ANY(%s) ORDER BY entity_id,provider,provider_key"""
            + (" FOR SHARE" if lock else ""), (ids,)):
        claims[mid].append((provider, key, current, version))
    expected = {book[row[0]]["international_key"] for row in pairs.values()}
    teams = {team for key in expected for team in key.split("|")[1:]}
    if lock:
        conn.execute("""SELECT entity_id FROM core.provider_ids WHERE provider='international_results'
                        AND entity_type='team' AND provider_key=ANY(%s) ORDER BY provider_key FOR SHARE""",
                     (sorted(teams),))
    owners = confirmed_owners(conn, {("match", k) for k in expected} | {("team", k) for k in teams},
                              provider="international_results")
    archived = confirmed_owners(conn, {("match", book[r[0]]["fbref"]) for r in pairs.values()
                                       if "fbref" in book[r[0]]}, provider="fbref")
    confirmed = {}
    for mid, home, away, stage, version in conn.execute(
            """SELECT m.id,m.home_team_name,m.away_team_name,r.name,m.xmin::text
               FROM core.matches m JOIN core.rounds r ON r.competition_season_id=m.competition_season_id AND r.id=m.round_id
               WHERE m.id=ANY(%s) AND m.group_name IS NULL AND m.computed_extra_time IS NULL
                 AND NOT EXISTS (SELECT FROM core.match_redirects x WHERE x.match_id=m.id)""", (ids,)):
        row = pairs[mid]
        sheet = book[row[0]]
        alias = sheet["international_key"]
        allowed = {("international_results", alias, True), ("opta", row[0], True)}
        if "fbref" in sheet:
            if archived.get(("match", sheet["fbref"])) != mid:
                continue
            allowed.add(("fbref", sheet["fbref"], True))
        if (alias.split("|")[1:] == [home, away] and stage == sheet["international_round"]
                and {c[:3] for c in claims[mid]} == allowed
                and (owners.get(("match", alias)), owners.get(("team", home)), owners.get(("team", away))) ==
                    (mid, row[12], row[13])):
            confirmed[mid] = (version, claims[mid])
    return confirmed


def _plan(conn, book, lock):
    rows = []
    keys = sorted(book)
    if lock:
        # Edition lock first, in the same order used by a fixture refresh.
        editions = sorted({ed for ed, in conn.execute(
            """SELECT m.competition_season_id FROM core.provider_ids o JOIN core.matches m ON m.id=o.entity_id
               WHERE o.entity_type='match' AND o.provider='opta' AND o.is_current AND o.provider_key=ANY(%s)""", (keys,))})
        for ed in editions:
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"fixture_ed:{ed}",))
        conn.execute("""SELECT id FROM core.competition_seasons WHERE id=ANY(%s) ORDER BY id FOR SHARE""",
                     (editions,))
        conn.execute("""SELECT c.entity_id FROM core.provider_ids c
                        JOIN core.competition_seasons cs ON cs.competition_id=c.entity_id
                        WHERE c.entity_type='competition' AND c.provider='opta' AND c.is_current AND cs.id=ANY(%s)
                        ORDER BY c.entity_id FOR SHARE OF c""", (editions,))
    query = _LOOKUP + (" FOR NO KEY UPDATE OF m FOR SHARE OF o,h,a" if lock else "")
    for offset in range(0, len(keys), 100):
        rows.extend(conn.execute(query, (keys[offset:offset+100],)).fetchall())
    # A provider key can still be active after its ownership has changed.
    # Verify both the key and its owner, in one batch across the whole plan.
    clubs = {("team", p) for row in rows for p in row[4:6]}
    owners = confirmed_owners(conn, clubs | {("match", row[0]) for row in rows}
                              | {("competition", row[9]) for row in rows if row[9]})
    verified = _confirmed_clubs(conn) if clubs - owners.keys() and any(
        "overlap" not in sheet and "clocks" not in sheet for sheet in book.values()) else set()
    linked = _shared_fixtures(conn, rows, book, lock)
    paired = _international_pairs(conn, rows, book, lock)
    counts = Counter(row[0] for row in rows)
    changes, held = [], {}
    for row in rows:
        key, mid, sid = row[:3]
        r = book[key]
        comp, ed, h, a, status, source, rev, computed, ht, at, decider, *values, protected, shared = row[10:]
        final, regular, extra, penalties = r["result"]
        scores = tuple(zip(values[::2], values[1::2]))
        if counts[key] != 1 or not _same(r, row) or h == a:
            held[key] = "fixture"
        elif status != "finished" or source != "opta" or protected or shared != ("pitch" in r):
            held[key] = "protected"
        elif shared and (mid not in linked or computed is not None or decider is not None):
            held[key] = "protected"
        elif "international_key" in r and mid not in paired:
            held[key] = "identity"
        elif (owners.get(("match", key)) != mid
              or ((not (r.get("archive") or r.get("cup")) or "overlap" in r and row[9] is not None)
                  and owners.get(("competition", row[9])) != comp)
              or any(owners.get(("team", p)) != t and (shared or "overlap" in r or "restart" in r
                                                        or "clocks" in r or (p, t) not in verified)
                     for p, t in zip(r["clubs"], (h, a)))):
            held[key] = "identity"
        elif "clocks" in r and (computed is not None or decider is not None or tuple(r["half"]) != (ht, at)
                                  or scores != r["result"] or row[9] != r["competition"]
                                  or row[9] and owners.get(("competition", row[9])) != comp):
            held[key] = "clock_anchor"
        elif ((ht is None) != (at is None)
              or not consistent((*final, ht, at, *regular, *extra, *penalties))
              or (decider and penalties == _NONE)
              or scores not in (r.get("before"), r["result"]) or (computed is not None and tuple(computed) != scores[3])):
            held[key] = "score"
        elif scores != r["result"] or computed is not None or not r.get("archive") or "overlap" in r or "clocks" in r:
            # A later file can replace only the list of goals. Recheck that list even if
            # the result is still right, without publishing an unchanged match.
            # Bind the receipt to the exact prior sheets without changing the report catalogue.
            sheet = r | {"retired": linked[mid]} if linked.get(mid) else r
            if mid in paired:
                sheet = sheet | {"international_claims": paired[mid]}
            changes.append(Change(key, mid, sid, ed, h, a, rev, computed, (ht, at), decider, scores, sheet))
    if overlaps := [c for c in changes if "overlap" in c.sheet]:
        changes = [c for c in changes if "overlap" not in c.sheet]
        changes.extend(cup_overlap.verify(conn, overlaps, held, lock))
    return sorted(changes), held, len(book) - len(counts)


def disputed_credits(conn, sid, seats):
    """Reject disputed scorers, missing ownership or proof from a different provider."""
    credits = {mid: [old.player for old, new in match.changes
                     if old.team != new.team or bool(old.own) != bool(new.own)]
               for mid, match in seats.items()}
    relevant = {mid: players for mid, players in credits.items() if players}
    if not relevant:
        return set()
    ids = sorted({pid for players in relevant.values() for pid in players if pid})
    actors = conn.execute(
        """SELECT k.entity_id,k.provider_key FROM core.provider_ids k
           JOIN core.players p ON p.id=k.entity_id AND p.merged_into IS NULL
           WHERE k.entity_type='player' AND k.provider='opta' AND k.is_current AND k.entity_id=ANY(%s)""",
        (ids,)).fetchall()
    owners = confirmed_owners(conn, {("player", key) for _, key in actors})
    confirmed = {pid for pid, key in actors if owners.get(("player", key)) == pid}
    ours = set(conn.execute(
        """SELECT match_id,family::text FROM ops.family_provenance
           WHERE provider='opta' AND family IN ('shots','player_stats') AND match_id=ANY(%s)
           UNION ALL SELECT match_id,'player_stats' FROM ops.opta_goal_figures
           WHERE season_id=%s AND match_id=ANY(%s)""", (list(relevant), sid, list(relevant))))
    family = {"shots": "shots", "figures": "player_stats"}
    return {mid for mid, players in relevant.items()
            if any(p not in confirmed for p in players) or (seats[mid].proof != "reviewed_own_goal"
                and (mid, family.get(seats[mid].proof)) not in ours)}


def _lock_events(conn, sid, mids):
    # A sequence number can be reused by an updated sheet. Wait for any
    # such writer before evaluating the evidence and hashing the plan.
    conn.execute("""SELECT match_id FROM ops.family_provenance WHERE match_id=ANY(%s)
                    ORDER BY match_id,family FOR SHARE""", (mids,))
    conn.execute("""SELECT seq FROM core.match_events
                    WHERE season_id=%s::smallint AND match_id=ANY(%s)
                    ORDER BY match_id,seq FOR NO KEY UPDATE""", (sid, mids))
    conn.execute("""SELECT shot_no FROM core.shots WHERE season_id=%s::smallint AND match_id=ANY(%s)
                    ORDER BY match_id,shot_no FOR SHARE""", (sid, mids))
    conn.execute("""SELECT player_id FROM ops.opta_goal_figures WHERE season_id=%s::smallint AND match_id=ANY(%s)
                    ORDER BY match_id,player_id FOR SHARE""", (sid, mids))


def _event_plan(conn, changes, *, lock):
    """Run the same event placement as the worker under the proposed result.

    The score alone never changes an actor or turns an ordinary goal into an
    own goal here. Never touch archived goal lists or another provider's events.
    """
    grouped = defaultdict(dict)
    for c in changes:
        if not c.sheet.get("archive") and "pitch" not in c.sheet:
            grouped[c.sid][c.mid] = c.sheet["result"]
    plan = {}
    for sid, scores in sorted(grouped.items()):
        mids = sorted(scores)
        if lock:
            _lock_events(conn, sid, mids)
        facts = halves.facts_of(conn, mids)
        for mid, (final, regular, extra, penalties) in scores.items():
            facts[mid] = facts[mid]._replace(final=final, at_90=final if regular == _NONE else regular,
                                              extra=extra != _NONE, shoot_out=penalties != _NONE)
        seats = halves.seat_events(conn, sid, mids, facts=facts, appended=False, dry_run=True, reviewed_phases=True)
        for mid, match in sorted(seats.items()):
            if not match.changes:
                continue
            if not facts[mid].extra and any(new.period == "extra_time" for old, new in match.changes):
                continue
            plan.setdefault(sid, {})[mid] = match.changes
    return plan


def _write_scores(conn, changes):
    pairs = [sum(c.sheet["result"], ()) for c in changes]
    changed = conn.execute(
        """UPDATE core.matches m SET home_score=q.h,away_score=q.a,home_score_90=q.h90,away_score_90=q.a90,
           home_score_et=q.het,away_score_et=q.aet,home_penalty_score=q.hp,away_penalty_score=q.ap,
           computed_shootout=NULL,computed_extra_time=NULL,revision=revision+1,updated_at=now()
           FROM unnest(%s::integer[],%s::smallint[],%s::smallint[],%s::smallint[],%s::smallint[],
                       %s::smallint[],%s::smallint[],%s::smallint[],%s::smallint[])
             AS q(id,h,a,h90,a90,het,aet,hp,ap) WHERE m.id=q.id""",
        ([c.mid for c in changes], *map(list, zip(*pairs))))
    if changed.rowcount != len(changes):
        raise RuntimeError("The reviewed result scope changed")


def _apply(conn, changes, events, penalties):
    store = Store(conn)
    if shared := [c for c in changes if "pitch" in c.sheet]:
        # Only replace the duration and retire any inference about it. Keep the final score and kicks.
        changed = conn.execute(
            """UPDATE core.matches m SET home_score_et=q.h,away_score_et=q.a,computed_extra_time=NULL,
                      revision=revision+1,updated_at=now()
               FROM unnest(%s::integer[],%s::bigint[],%s::smallint[],%s::smallint[]) AS q(id,rev,h,a)
               WHERE m.id=q.id AND m.revision=q.rev
                 AND (m.home_score_et,m.away_score_et) IS DISTINCT FROM (q.h,q.a)""",
            tuple(map(list, zip(*[(c.mid, c.revision, *c.sheet["result"][2]) for c in shared]))))
        if changed.rowcount != len(shared):
            raise RuntimeError("The reviewed duration scope changed")
    if overlaps := [c for c in changes if "overlap" in c.sheet]:
        cup_overlap.write(conn, overlaps)
    # Event-only receipts do not own any score column or its provenance.
    event_only = {c.mid for c in changes if c.before == c.sheet["result"] and c.computed is None
                  and c.mid in events.get(c.sid, {})}
    if event_only:
        changed = conn.execute("UPDATE core.matches SET revision=revision+1,updated_at=now() WHERE id=ANY(%s)",
                               (sorted(event_only),))
        if changed.rowcount != len(event_only):
            raise RuntimeError("The reviewed event scope changed")
    if ordinary := [c for c in changes if c.mid not in event_only and "pitch" not in c.sheet and "overlap" not in c.sheet]:
        _write_scores(conn, ordinary)
    for sid, matches in events.items():
        halves._write_events(conn, sid, matches)
    for c in changes:
        r = c.sheet
        scopes = [(None, c.home), (None, c.away)]
        facts = halves.Facts(home=c.home, away=c.away)
        moves = events.get(c.sid, {}).get(c.mid, ())
        if c.mid in penalties:
            from . import reviewed_clocks
            reviewed_clocks.mark_penalties(conn, c.sid, c.mid, penalties[c.mid])
            scopes.extend((p.player, p.team) for p in penalties[c.mid])
        for old, new in moves:
            for event in (old, new):
                scopes.extend((p, event.scorer(facts)) for p in (event.player, event.related) if p)
        if c.mid in event_only and c.mid not in penalties and not any(old.kind == "goal" for old, _ in moves):
            store._dirty(c.mid, c.edition, scopes, edition_wide=False, kinds=())
            continue
        # An edition-wide replay of an external table can discard its imported standings.
        score_changed = r["result"][0] != c.before[0]
        store._dirty(c.mid, c.edition, scopes, edition_wide=score_changed and not (r.get("archive") or r.get("cup")))
        if r.get("archive"):
            store._bump("archive_season", c.sid)
    store._flush_dirty_scopes()
    store._flush_versions()


def repair(conn, *, dry_run, at_most, plan_sha256, key, overlap=False, restarts=False, clocks=False):
    """Preview and apply the exact reviewed changes together, including any event corrections."""
    report = dict(status="ok", dry_run=dry_run, matches=0, updated=0)
    if (dry_run and (at_most is not None or plan_sha256 is not None)
            or not dry_run and (at_most is None or not 1 <= at_most <= 2000
                                or not re.fullmatch("[a-f0-9]{64}", plan_sha256 or ""))):
        return report | {"status": "invalid_scope"}
    try:
        # The operations share replay checks, never the scope of a write.
        if clocks:
            from . import reviewed_clocks
            book = reviewed_clocks.sheets()
        elif restarts:
            from . import cup_restarts
            book = cup_restarts.sheets()
        else:
            book = {k: r for k, r in reports().items() if ("overlap" in r) == overlap}
    except (ValueError, KeyError, TypeError, AttributeError, OSError):
        return report | {"status": "invalid_evidence"}
    if (overlap or restarts or clocks) and not dry_run and at_most > len(book):
        return report | {"status": "invalid_scope"}
    if key is not None:
        if key not in book:
            return report | {"status": "not_found"}
        book = {key: book[key]}
    with conn.transaction():
        if restarts or clocks:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        conn.execute("SET LOCAL lock_timeout='3s'")
        if not conn.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('vega_v2_panna_sync',0))").fetchone()[0]:
            return report | {"status": "busy"}
        changes, held, absent = _plan(conn, book, lock=not dry_run)
        penalties = {}
        if clocks:
            events, penalties = reviewed_clocks.plan(conn, changes, held, lock=not dry_run)
        else:
            events = _event_plan(conn, changes, lock=not dry_run)
        if restarts:
            for c in changes:
                scope = events.get(c.sid, {})
                if c.mid in scope and not cup_restarts.verified(conn, c, scope[c.mid], lock=not dry_run):
                    held[c.key] = "restart"
                    del scope[c.mid]
                    if not scope:
                        del events[c.sid]
        # A coincidentally correct inference must also be adopted as a reported
        # shoot-out. Otherwise a later partial list of attempts could remove it.
        changes = [c for c in changes if not (restarts or clocks) and (c.before != c.sheet["result"] or c.computed is not None)
                   or c.mid in events.get(c.sid, {})]
        payload = [key, changes, events]
        if penalties:
            payload.append(penalties)
        receipt = json.dumps(payload, sort_keys=True, allow_nan=False).encode()
        touched = {(mid, old.seq) for group in events.values() for mid, pairs in group.items() for old, _ in pairs}
        touched.update((mid, p.original) for mid, items in penalties.items() for p in items)
        report.update(matches=len(changes), held=held, absent=absent, plan=hashlib.sha256(receipt).hexdigest(),
                      events=len(touched),
                      phases={name: sum(c.before[i] != c.sheet["result"][i] for c in changes)
                              for i, name in enumerate(("final", "regular", "extra", "penalties"))})
        if dry_run:
            return report
        if len(changes) > at_most:
            return report | {"status": "over_limit"}
        if report["plan"] != plan_sha256 or not changes:
            return report | {"status": "changed"}
        _apply(conn, changes, events, penalties)
        paired = {c.key: c for c in changes if "international_key" in c.sheet}
        if paired:
            after, withheld, missing = _plan(conn, {k: book[k] for k in paired}, False)
            if (withheld or missing or len(after) != len(paired) or any(
                    c.mid != paired[c.key].mid or c.revision != paired[c.key].revision + 1
                    or c.before != c.sheet["result"] or c.half != paired[c.key].half
                    or c.sheet["international_claims"][1] != paired[c.key].sheet["international_claims"][1]
                    for c in after)):
                raise psycopg.Rollback()
        return report | {"updated": len(changes)}
    return report | {"status": "changed"}
