"""Two reviewed goal-only sheets. The first leg is evidence, never a write target."""
from functools import cache
from hashlib import sha256
import json
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

from . import archive_goal_pairs, archive_knockouts, archive_sides, archive_stage_proof


BOOK = Path(__file__).resolve().parents[1] / "sources/data/reviewed_archive_cup_legs.json"
_PROOF = "93db247a3a125d9bf7afe38d440e71ef6e63cbad323c79ea0e41df3b8a9d2578"


class Sheet(NamedTuple):
    mid: int
    revision: int
    season: int
    edition: int
    country: str
    date: str
    teams: list
    owners: list
    header: str
    events: str
    file: str
    lines: list
    label_sha256: str
    score: list
    first: str | None
    printed: list | None
    regulation: list | None
    extra: list | None
    kicks: list | None
    urls: list
    note: str
    retirement: None = None

    @property
    def phases(self):
        return tuple(v for pair in (self.regulation, self.extra, self.kicks) for v in (pair or (None, None)))


def _valid(key, sheet, data):
    from .reviewed_results import _reachable_kicks

    if (sheet.file != key.split(":")[1] + ".csv.gz" or sheet.file not in data["files"]
            or key.split(":")[2] != sheet.date or len(sheet.lines) != sum(sheet.score)
            or not sheet.lines or sheet.lines != sorted(set(sheet.lines)) or not sheet.urls or not sheet.note
            or len(set(sheet.owners)) != 2 or sheet.retirement):
        return False
    for name, owner in zip(sheet.teams, sheet.owners, strict=True):
        if data["clubs"][archive_sides._alias(sheet.country, name)][:2] != [owner, True]:
            return False
    if sheet.kicks is None:
        return sheet.first is None and sheet.printed is None and sheet.phases == (None,) * 6
    if (sheet.score != sheet.regulation or sheet.score != sheet.extra or not _reachable_kicks(sheet.kicks)
            or len({urlsplit(url).hostname for url in sheet.urls}) < 2):
        return False
    if sheet.first:
        prior = data["sheets"][sheet.first]
        return (prior.kicks is None and prior.date < sheet.date and prior.season == sheet.season
                and prior.edition == sheet.edition and prior.owners[::-1] == sheet.owners
                and prior.teams[::-1] == sheet.teams and sheet.printed == sheet.kicks
                and sheet.score[0] + prior.score[1] == sheet.score[1] + prior.score[0])
    # The only override in this sealed ledger is an undecided title, never
    # a different winner or a blanket interpretation of another 0:0.
    return sheet.printed == [0, 0] and sheet.score[0] == sheet.score[1]


@cache
def book():
    raw = BOOK.read_bytes()
    if sha256(raw).hexdigest() != _PROOF:
        raise ValueError("archive cup leg evidence changed")
    data = json.loads(raw)
    sheets = data["sheets"] = {key: Sheet(**row) for key, row in data["sheets"].items()}
    if (len(sheets) != 3 or len({r.mid for r in sheets.values()}) != 3
            or sum(r.kicks is not None for r in sheets.values()) != 2
            or sum(r.first is not None for r in sheets.values()) != 1
            or not all(_valid(key, r, data) for key, r in sheets.items())):
        raise ValueError("inconsistent archive cup leg evidence")
    return data


# Supplement the shared archive checks for modern ownership and derived scores.
_CLAIMS = """
SELECT m.id FROM core.matches m
JOIN core.competition_seasons cs ON cs.id=m.competition_season_id AND cs.season_id=m.season_id
WHERE m.id=ANY(%s::int[]) AND (
       m.computed_extra_time IS NOT NULL OR m.kickoff_at IS NOT NULL
       OR m.referee_id IS NOT NULL OR m.venue_id IS NOT NULL OR cs.cup_key IS NOT NULL
       OR EXISTS (SELECT 1 FROM ops.identity_blocked_entities b WHERE b.entity_type='match' AND b.entity_id=m.id)
       OR EXISTS (SELECT 1 FROM ops.archive_removals a WHERE a.kind='match'
                  AND (a.id=m.id OR (a.season_id=m.season_id AND a.archive_key=m.archive_key)))
       OR EXISTS (SELECT 1 FROM ops.match_observations a WHERE a.match_id=m.id)
       OR EXISTS (SELECT 1 FROM ops.stat_observations a WHERE a.match_id=m.id)
       OR EXISTS (SELECT 1 FROM ops.match_reports a WHERE a.match_id=m.id)
       OR EXISTS (SELECT 1 FROM ops.provider_games a WHERE a.match_id=m.id)
       OR EXISTS (SELECT 1 FROM core.match_highlights a WHERE a.match_id=m.id))
"""
_ACTIONS = """
SELECT match_id FROM core.match_actions WHERE season_id=%(sid)s::smallint AND match_id=ANY(%(mids)s::int[])
UNION ALL
SELECT match_id FROM ops.match_report_actions WHERE season_id=%(sid)s::smallint AND match_id=ANY(%(mids)s::int[])
"""


def _plan(conn, *, lock):
    data = book()
    sheets = data["sheets"]
    ids = sorted(r.mid for r in sheets.values())
    protected = {mid for mid, in conn.execute(_CLAIMS, (ids,))}
    for sid in sorted({r.season for r in sheets.values()}):
        params = dict(sid=sid, mids=sorted(r.mid for r in sheets.values() if r.season == sid))
        for probe in (archive_goal_pairs._EXTRA, _ACTIONS):
            protected.update(mid for mid, in conn.execute(probe, params))

    verified = set()

    def propose(row, sheet, goals):
        mid, revision, sid, _, key = row[:5]
        if (mid in protected or row[17:19] != tuple(sheet.score)
                or (sheet.first and sheet.first not in verified)
                or (sheet.kicks is None and revision != sheet.revision)
                or any(g[2] is None or g[2] > 90 or g[3] is not None for g in goals)):
            return
        score = tuple(sheet.score)
        return archive_stage_proof.Patch(mid, sid, key, sheet.phases, sheet.revision, score, score)

    def check(group, seal):
        return archive_stage_proof.plan(conn, lock=lock, book=dict(sheets=group, clubs=data["clubs"]),
                                        proof=seal, propose=propose)

    # Reuse the same checks for the first leg, but consume its result here.
    # No witness can enter the write plan or the post-write known set.
    witness = {k: r for k, r in sheets.items() if r.kicks is None}
    report, evidence, _ = check(witness, _PROOF)
    verified.update(p.key for p in evidence)
    seal = archive_sides._digest([_PROOF, report["plan_sha256"], sorted(protected)])
    return check({k: r for k, r in sheets.items() if r.kicks is not None}, seal)


def repair(conn, *, dry_run=False, at_most=None, plan_sha256=None):
    return archive_knockouts._repair(conn, _plan, 2, dry_run=dry_run, at_most=at_most, plan_sha256=plan_sha256)


def source_matches(sheet, match, known, loader):
    """Check all title versions and row identities before resolving a club or round."""
    if (match.get("country") != sheet.country or known[3:5] != tuple(sheet.owners)
            or sheet.kicks is None and known[2] != sheet.revision):
        return False
    if any(loader._key("team", archive_sides._alias(sheet.country, team)) != owner
           for team, owner in zip(sheet.teams, sheet.owners)):
        return False
    goals = match.get("goals") or []
    return (len(goals) == len(sheet.lines)
            and all(g.get("sourceFile") == sheet.file and g.get("sourceRow") == line
                    and sha256((g.get("match") or "").encode()).hexdigest() == sheet.label_sha256
                    for g, line in zip(goals, sheet.lines)))
