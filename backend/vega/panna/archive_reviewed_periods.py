"""Publish reviewed cup periods without changing a result, a goal or either club.

A score-only sheet can be a scoring draw. Its dated match reports establish
the periods. The absence of events proves only that the input has not changed.
An English return also needs its unchanged first leg in the same round.
The separately reviewed European return must still prove every goal, the
original club identities and its first leg.
"""
from functools import cache, partial
from hashlib import sha256
import json
from typing import NamedTuple
from urllib.parse import urlsplit

from .. import archive_regulation
from . import archive_club_proof as clubs, archive_knockouts, archive_sides as sides, archive_stage_proof as proof

BOOK = sides.BOOK.with_name("reviewed_archive_periods.json")
_PROOF = "2239dab77b67f373b2daa9d76684c726588a532c2717a50659cb6d49141dd5b4"
_EMPTY = sides._digest([])


class Opener(NamedTuple):
    """A first leg is a read-only witness. It has no proposed periods."""
    mid: int
    revision: int
    header: str
    result_line: int
    date: str
    final: list
    lines: list | tuple = ()
    events: str = _EMPTY
    retirement: None = None

    @property
    def phases(self):
        return (None,) * 6


class Sheet(NamedTuple):
    mid: int
    revision: int
    header: str
    result_line: int | None
    first: list | None  # CSV line (or witnessed match id), home and away at the first ground
    final: list
    regulation: list
    extra: list | None
    kicks: list | None
    urls: list
    note: str | None = None
    lines: list | tuple = ()
    events: str = _EMPTY
    label: str | None = None
    retirement: None = None

    @property
    def phases(self):
        return (*self.regulation, *(self.extra or (None, None)), *(self.kicks or (None, None)))


def _return_matches(key, sheet):
    record = clubs._book()["matches"].get(key)
    prior = archive_regulation.reviewed().get(key)
    if not record or not prior or not sheet.first or not sheet.label:
        return False
    original = record["sheet"]
    leg = clubs._book()["witnesses"].get(str(sheet.first[0]))
    return (sheet.mid == original.mid and sheet.revision == 2 and sheet.kicks is None
            and sha256(sheet.label.encode()).hexdigest() == original.label_sha256
            and sheet.lines == original.lines == prior["evidence"]["goals"]["lines"]
            and sheet.extra == sheet.final == prior["final"] and sheet.regulation == prior["regulation"]
            and record["witnesses"] == sheet.first[:1] and leg
            and leg[0:2] == [original.season, record["edition_id"]] and leg[2] < prior["date"]
            and leg[3:7] == [*reversed(record["teams"]), original.away, original.home]
            and leg[7:9] == sheet.first[1:])


def _valid(key, sheet):
    from .reviewed_results import _reachable_kicks, _reference

    if (sheet.retirement or not all(_reference(url) for url in sheet.urls)
            or len({urlsplit(url).hostname for url in sheet.urls}) < 2
            or not all(archive_regulation._pair(p) for p in (sheet.regulation, sheet.final))
            or any(r > f for r, f in zip(sheet.regulation, sheet.final))
            or (sheet.extra is None and (not sheet.kicks or sheet.regulation != sheet.final))
            or (sheet.extra is not None and sheet.extra != sheet.final)):
        return False
    prior_home, prior_away = sheet.first[1:] if sheet.first else (0, 0)
    if sheet.regulation[0] + prior_away != sheet.regulation[1] + prior_home:
        return False
    if sheet.kicks is not None and (not archive_regulation._pair(sheet.kicks)
                                    or not _reachable_kicks(sheet.kicks)
                                    or sheet.final[0] + prior_away != sheet.final[1] + prior_home):
        return False
    if sheet.result_line is None:
        return _return_matches(key, sheet)
    return (key.startswith("r:engsoccerdata/leaguecup/all/") and sheet.revision == 1
            and sheet.result_line > 1 and (not sheet.first or sheet.first[0] != sheet.result_line)
            and sheet.final[0] == sheet.final[1] and not sheet.lines and not sheet.label and sheet.events == _EMPTY)


@cache
def book():
    raw = BOOK.read_bytes()
    if sha256(raw).hexdigest() != _PROOF:
        raise ValueError("archive period evidence changed")
    data = json.loads(raw, object_pairs_hook=archive_regulation._distinct)
    sheets = {key: Sheet(**entry) for key, entry in data["sheets"].items()}
    openers = {key: Opener(**entry) for key, entry in data["openers"].items()}
    replays = sheets | openers
    # CSV lines identify unique first legs in this file. Require exactly one
    # reverse fixture per referenced line, within the same competition year.
    expected = sorted((s.first[0], k.rsplit(":", 1)[0], s.first[1:])
                      for k, s in sheets.items() if s.result_line and s.first)
    actual = sorted((s.result_line, k.rsplit(":", 1)[0], s.final) for k, s in openers.items())
    if (sheets.keys() & openers.keys() or expected != actual
            or len({s.mid for s in replays.values()}) != len(replays)
            or len({s.result_line for s in replays.values()}) != len(replays)
            or any(s.retirement or not archive_regulation._pair(s.final)
                   or (s.lines and len(s.lines) != sum(s.final)) for s in openers.values())
            or not all(_valid(key, sheet) for key, sheet in sheets.items())):
        raise ValueError("inconsistent archive period evidence")
    return data | {"sheets": sheets, "openers": openers, "replays": replays}


def _propose(row, sheet, goals):
    score = tuple(sheet.final)
    if row[17:19] != score:
        return
    if sheet.lines and not isinstance(sheet, Opener):
        original = clubs._book()["matches"][row[4]]["sheet"]
        if (sides._digest([g[:7] for g in goals]) != original.goals_sha256
                or [[g[1], g[5], g[6]] for g in goals] != archive_regulation.reviewed()[row[4]]["evidence"]["timeline"]):
            return
    return proof.Patch(row[0], row[2], row[4], sheet.phases, sheet.revision, score, score)


def _check_empty(row, sheet, context, goals, bindings, retired, propose):
    # No event, including a non-goal or late provider annotation, may appear
    # on this exact results-only row. Never fabricate a goal for the common check.
    if goals or sheet.lines or sheet.events != _EMPTY or not sheet.result_line:
        return "events"
    return proof._check_total(row, sheet, context, goals, bindings, retired, propose, total=tuple(sheet.final))


def _openers(conn, data, lock):
    """Bind the witness versions and facts without admitting any to the write set."""
    verified = {}

    def check(row, sheet, context, goals, bindings, retired, propose):
        if not sheet or row[1] != sheet.revision or row[14] != sheet.date:
            return "first_leg"
        verify = proof._check if sheet.lines else _check_empty
        result = verify(row, sheet, context, goals, bindings, retired, propose)
        if not isinstance(result, proof.Patch):
            return "first_leg"
        verified[sheet.result_line] = (row, context[:2])
        return "known"

    witnesses = dict(sheets=data["openers"], clubs=data["clubs"])
    report, _, _ = proof.plan(conn, lock=lock, book=witnesses, proof=_PROOF,
                              check=check, propose=_propose, reordered=data["openers"])
    return verified, report["plan_sha256"]


def _reverse_fixture(row, context, first, openers):
    if not context or not row[14] or first[0] not in openers:
        return False
    prior, place = openers[first[0]]
    return (prior[2:4] == row[2:4] and prior[11:14] == row[11:14] and place == context[:2]
            and prior[14] < row[14] and prior[5:7] == row[5:7][::-1]
            and prior[15:17] == row[15:17][::-1] and prior[17:19] == tuple(first[1:]))


def _plan(conn, *, lock, witness_seals=None):
    data = book()
    openers, opening_proof = _openers(conn, data, lock)
    returns = [(s.mid, key, s.label, clubs._book()["matches"][key])
               for key, s in data["sheets"].items() if s.lines]
    owners, receipts = clubs._original_owners(conn, returns, lock)
    witnessed, legs = clubs._witnesses(conn, lock)
    seal = sides._digest([_PROOF, opening_proof, clubs._PROOF, receipts, legs])
    # The targets get new versions when published. Every witness, including
    # its physical version, must instead remain identical through the final read.
    if witness_seals is not None:
        witness_seals.add(seal)
        if len(witness_seals) != 1:
            raise archive_knockouts._PlanChanged

    def check(row, sheet, context, goals, bindings, retired, propose):
        if not sheet:
            return "fixture"
        if sheet.result_line:
            if sheet.first and not _reverse_fixture(row, context, sheet.first, openers):
                return "first_leg"
            return _check_empty(row, sheet, context, goals, bindings, retired, propose)
        # One European alias was merged before the club correction. Bind it
        # only to the owners proved by that correction and the reverse fixture.
        record = clubs._book()["matches"][row[4]]
        if (sheet.mid not in owners or sheet.first[0] not in witnessed
                or list(row[5:7]) != record["teams"] or row[3] != record["edition_id"]):
            return "identity"
        verified = dict(zip(sides._keys(row[4], record["sheet"]), record["teams"], strict=True))
        return proof._check(row, sheet, context, goals, verified, retired, propose)

    # Use the full modern-claims probes even though no event is being reordered.
    return proof.plan(conn, lock=lock, book=data, proof=seal,
                      check=check, propose=_propose, reordered=data["sheets"])


def repair(conn, *, dry_run=False, at_most=None, plan_sha256=None):
    plan = partial(_plan, witness_seals=set())
    return archive_knockouts._repair(conn, plan, len(book()["sheets"]), dry_run=dry_run,
                                     at_most=at_most, plan_sha256=plan_sha256)


def source_matches(sheet, match, known, loader):
    """Stop a changed replay before the loader can create a club or a round."""
    if (not known or sheet.mid != known[0] or not sheet.result_line or match.get("heldGoals")
            or (isinstance(sheet, Opener) and known[2] != sheet.revision)
            or len(match.get("goals") or []) != len(sheet.lines)
            or match.get("country") != "Angleterre" or not match.get("source")):
        return False
    return all(loader._key("team", sides._alias(match["country"], match.get(side))) == owner
               for side, owner in zip(("team1", "team2"), known[3:5]))
