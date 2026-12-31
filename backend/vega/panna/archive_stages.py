"""Recover reviewed cup stages without changing a published score, event or participant."""

from functools import cache
import hashlib
import json
from pathlib import Path
from typing import NamedTuple

from . import archive_beneficiaries, archive_knockouts, archive_stage_proof


BOOK = Path(__file__).resolve().parents[1] / "sources/data/reviewed_archive_stages.json"
_PROOF = "3ec923239d01584215a797886e67f12ee1b543c19908f431df21ebe6c29b294f"


class Periods(NamedTuple):
    regulation: list | None
    extra: list | None
    stoppage: int | None  # index of a confirmed second-half goal filed after 90
    source: str
    method: str
    urls: list
    digest: str


class Sheet(NamedTuple):
    mid: int
    revision: int
    header: str
    events: str
    marker: str
    printed: list
    regulation: list | None
    first: list | None  # score of first leg in return order, first-leg result line
    retirement: list | None
    file: str
    lines: list
    result: list | None
    label_sha256: str
    periods: Periods | None
    arbitration: dict | None

    @property
    def phases(self):
        # The i.E. title identifies only the kicks. Direct kicks and extra
        # time each require independent period evidence.
        regulation = self.periods.regulation if self.periods else self.regulation
        extra = self.periods.extra if self.periods else self.printed
        kicks = None
        if self.marker == "i.E.":
            kicks = self.arbitration["confirmed"] if self.arbitration else self.printed
        return tuple(v for pair in (regulation, extra, kicks) for v in (pair or (None, None)))


def _consistent(sheet, key, data):
    if (f"worldclub/goals/{sheet.file}" not in data["files"]
            or not sheet.lines or sheet.lines != sorted(set(sheet.lines))
            or sheet.marker not in ("n.V.", "i.E.")
            or (key.startswith("r:") != bool(sheet.result))
            or (sheet.result and sheet.result[0] not in data["files"])
            or (sheet.first and (not sheet.result or sheet.first[2] == sheet.result[1]))):
        return False
    prior = archive_beneficiaries.sheets().get(key)
    if prior and (prior.mid != sheet.mid or prior.revision + 1 != sheet.revision
                  or prior.file != sheet.file or prior.lines != sheet.lines
                  or prior.retirement != sheet.retirement or prior.regulation is not None):
        return False
    review = sheet.periods
    if review and (sheet.regulation is not None or review.source not in data["reviews"]
                   or not review.urls or len(review.digest) != 64):
        return False
    decision = sheet.arbitration
    if sheet.marker == "n.V.":
        return (decision is None and sum(sheet.printed) == len(sheet.lines)
                and (review.extra == sheet.printed if review else sheet.regulation is not None))
    if not review or len(set(sheet.printed)) != 2:
        return False
    if decision:
        h, a = decision["confirmed"]
        if (decision["match_id"] != sheet.mid or decision["file_shootout"] != sheet.printed
                or h == a or (h > a) != (sheet.printed[0] > sheet.printed[1])
                or not decision["official"] or not decision["reference"] or len(decision["proof_hash"]) != 64):
            return False
    return True


@cache
def book():
    raw = BOOK.read_bytes()
    if hashlib.sha256(raw).hexdigest() != _PROOF:
        raise ValueError("unreviewed archive stages")
    data = json.loads(raw)
    if (data["periods"].keys() | data["arbitrations"].keys()) - data["sheets"].keys():
        raise ValueError("unbound archive stage evidence")
    seen = set()
    for key, values in data["sheets"].items():
        periods = data["periods"].get(key)
        sheet = Sheet(*values, Periods(*periods) if periods else None, data["arbitrations"].get(key))
        if sheet.mid in seen or not _consistent(sheet, key, data):
            raise ValueError("inconsistent archive stage evidence")
        seen.add(sheet.mid)
        data["sheets"][key] = sheet
    return data


def _propose(row, sheet, goals):
    mid, _, sid, _, key = row[:5]
    score = row[17:19]
    left, right = sheet.first[:2] if sheet.first else (0, 0)
    if sheet.marker == "i.E.":
        if score[0] + left != score[1] + right:
            return
        review = sheet.arbitration
        if review and (review["date"], *review["teams"], *review["final"]) != row[14:19]:
            return
    elif score != tuple(sheet.printed):
        return
    clocks = [g[2] for g in goals]
    scores = [(0, 0), *(g[5:7] for g in goals)]
    if sheet.periods:
        regulation, extra, stoppage = sheet.periods[:3]
        if (extra or regulation) and tuple(extra or regulation) != score:
            return
        if regulation is not None:
            # Even a confirmed 90 must occur in the score progression.
            # An unknown clock never proves a period but does not disprove
            # an external report. An incompatible known one does.
            cut = sum(regulation)
            if (left + regulation[0] != right + regulation[1] or cut >= len(scores)
                    or scores[cut] != tuple(regulation)
                    or any(t and ((t <= 90 or i == stoppage) != (i < cut)) for i, t in enumerate(clocks))):
                return
    else:
        # A 90+ goal is still in regulation. A bare 91 could be stoppage
        # time too. Only use a unique level aggregate after the last known
        # regulation goal. Missing/zero clocks cannot prove a split.
        if not all(clocks) or clocks != sorted(clocks):
            return
        start = sum(t <= 90 for t in clocks)
        cuts = [[a, b] for a, b in scores[start:] if left + a == right + b]
        if cuts != [sheet.regulation]:
            return
    return archive_stage_proof.Patch(mid, sid, key, sheet.phases, sheet.revision, score, score)


def _plan(conn, *, lock):
    from . import archive_goal_order
    return archive_stage_proof.plan(conn, lock=lock, book=book(), proof=_PROOF, propose=_propose,
                                    check=archive_goal_order.stage_check, reordered=archive_goal_order.decisions())


def repair(conn, *, dry_run=False, at_most=None, plan_sha256=None):
    return archive_knockouts._repair(conn, _plan, len(book()["sheets"]), dry_run=dry_run,
                                     at_most=at_most, plan_sha256=plan_sha256)


def same_replay(sheet, known, before, candidate, goals, country, *, clubs=None):
    """Recognize identical facts before any club binding or event write."""
    from .archive_sides import _alias

    mid, _, rev, home, away = known
    if clubs is None and rev == sheet.revision + 2:
        from .archive_goal_order import replay
        sheet, goals = replay(sheet, before, goals, home, away)
    if (mid != sheet.mid or rev not in (sheet.revision, sheet.revision + 1)
            or not home or not away or home == away or len(goals) != len(sheet.lines)
            or goals != before["goals"] or len(goals) != len(before["events"])):
        return False
    stored = before["row"]
    for side, owner in (("home", home), ("away", away)):
        alias = _alias(country, stored[side + "_team_name"])
        binding = (book()["clubs"] if clubs is None else clubs).get(alias)
        if not binding or binding[0] != owner:
            return False
    expected = sheet.phases if rev == sheet.revision + 1 else (None,) * 6
    for name, value in zip(archive_knockouts._COLUMNS, expected):
        target = None if value is None else str(value)
        if stored[name] != target or candidate[name] not in (None, target):
            return False
        candidate[name] = target
    return candidate == stored
