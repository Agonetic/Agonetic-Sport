"""Five retained Worldclub sheets whose club names alone are not usable.

The unchanged archive manifest keeps these keys on hold for ordinary imports.
Each decision below additionally binds both clubs' external identities and
either the previous leg or two independent club appearances. No global
spelling is created or reassigned.
"""

from collections import Counter, defaultdict
from functools import cache
import hashlib
import json

from . import archive_sides as sides
from .catalog import UNINDEXED_MIG188_TEAM_TABLES

BOOK = sides.BOOK.with_name("reviewed_archive_club_proofs.json")
_PROOF = "995be3df976e16ba0805ed7d9a6dec42167e1a970b6dbde1a8eb7f88b6c3107b"


@cache
def _book():
    raw = BOOK.read_bytes()
    if hashlib.sha256(raw).hexdigest() != _PROOF:
        raise ValueError("archive club proof changed")
    book = json.loads(raw)
    if set(book["matches"]) != set(sides._book()["held"]):
        raise ValueError("archive holds changed")
    for record in book["matches"].values():
        record["sheet"] = sides.Sheet(*record["sheet"])
    return book


# Club proofs name an exact provider key, active flag, sealed owner and
# active flag, and whether an approved correction exists. Require absence
# of a conflicting claim even on a missing archive key (Derry and Ethnikos).
_REGISTRY = """
SELECT k.provider::text,k.key,b.entity_id,b.is_current,c.provider_key IS NOT NULL,c.entity_id,c.is_current,
       coalesce(b.withheld OR b.redirected,false) OR n.provider_key IS NOT NULL OR a.provider_key IS NOT NULL
       OR r.provider_key IS NOT NULL OR l.quarantined_at IS NOT NULL, l.entity_id
FROM unnest(%s::core.provider[],%s::text[]) k(provider,key)
LEFT JOIN ops.identity_baseline_keys b ON b.entity_type='team' AND (b.provider,b.provider_key)=(k.provider,k.key)
LEFT JOIN ops.identity_corrected_keys c ON c.entity_type='team' AND (c.provider,c.provider_key)=(k.provider,k.key)
LEFT JOIN ops.native_identity_conflicts n ON n.entity_type='team' AND (n.provider,n.provider_key)=(k.provider,k.key)
LEFT JOIN ops.native_identity_additions a ON a.entity_type='team' AND (a.provider,a.provider_key)=(k.provider,k.key)
LEFT JOIN ops.identity_review r ON r.entity_type='team' AND (r.provider,r.provider_key)=(k.provider,k.key)
LEFT JOIN ops.provider_links l ON l.entity_type='team' AND (l.provider,l.provider_key)=(k.provider,k.key)
ORDER BY 1,2
"""


def _owners(conn, candidates, lock):
    return _original_owners(conn, [(row[0], row[2], row[8], record) for row, record in candidates], lock)


def _original_owners(conn, candidates, lock):
    """Check the original combined label even after both names have been restored."""
    book = _book()
    clubs = {int(k): (v["name"], v["country"], v["keys"]) for k, v in book["clubs"].items()}
    # A legacy team has exactly one key, the original combined label.
    for _, _, label, record in candidates:
        alias = sides._alias("Europe", label)
        legacy = record["sheet"].legacy
        clubs[legacy] = (label, None, [("vega", alias, True, legacy, True, False)])
    parents = {origin for _, _, keys in clubs.values() for _, _, _, origin, *_ in keys}
    ids = sorted(set(clubs) | parents)
    keys = {(p, k) for _, _, items in clubs.values() for p, k, *_ in items}
    claims = {mid: {("vega", k) for k in sides._keys(key, r["sheet"])} for mid, key, _, r in candidates}
    if 617026 in claims:
        # UEFA identifies Ethnikos by 3306. The reviewed registry had no
        # such link, so any later claim must be checked independently.
        claims[617026].add(("uefa", "3306"))
    missing = set().union(*claims.values()) - keys
    keys = sorted(keys | missing)
    suffix = " FOR SHARE" if lock else ""
    teams = {r[0]: r[1:] for r in conn.execute("""
        SELECT id,name,country_code,is_national IS TRUE,merged_into,xmin::text
        FROM core.teams WHERE id=ANY(%s::int[]) ORDER BY id""" + suffix, (ids,))}
    links = {r[:2]: r[2:] for r in conn.execute("""
        SELECT provider::text,provider_key,entity_id,is_current,xmin::text FROM core.provider_ids
        WHERE entity_type='team' AND (entity_id=ANY(%s::int[])
          OR (provider='vega' AND provider_key=ANY(%s::text[]))
          OR (provider='uefa' AND provider_key=ANY(%s::text[])))
        ORDER BY provider,provider_key""" + suffix,
        (ids, sorted(k for p, k in missing if p == "vega"), sorted(k for p, k in missing if p == "uefa")))}
    sealed = {r[:2]: r[2:] for r in conn.execute(_REGISTRY, tuple(map(list, zip(*keys))))}
    blocks = conn.execute("""SELECT provider::text,provider_key,entity_id FROM ops.identity_guard_blocks
        WHERE entity_type='team' AND (entity_id=ANY(%s::int[]) OR provider_key=ANY(%s::text[]))
        ORDER BY 1,2,3""", (ids, sorted({k for _, k in keys} | {k for _, k in links}))).fetchall()
    blocked = {r[2] for r in blocks} | {links[r[:2]][0] for r in blocks if r[:2] in links}
    blocked_keys = {r[:2] for r in blocks}

    def agrees(tid, item):
        provider, key, active, original, original_active, corrected = item
        pair = provider, key
        if pair in blocked_keys or links.get(pair, ())[:2] != (tid, active):
            return False
        # The former Turkish and European keys point to merged clubs.
        # Neither an arbitrary owner change nor an unregistered replacement
        # for the corrected domestic key is a witness.
        if original != tid and (original not in teams or teams[original][3] != tid or original in blocked):
            return False
        correction = (tid, active) if corrected else (None, None)
        linked = tid if provider == "transfermarkt" else None
        return sealed[pair] == (original, original_active, corrected, *correction, False, linked)

    counts = Counter(v[0] for v in links.values())
    valid = {tid for tid, (name, country, items) in clubs.items()
             if teams.get(tid, ())[:4] == (name, country, False, None) and tid not in blocked
             and (str(tid) in book["clubs"] or counts[tid] == 1)
             and all(agrees(tid, item) for item in items)}
    unclaimed = {k for k in missing if k not in links and k not in blocked_keys
                 and sealed[k] == (None, None, False, None, None, False, None)}
    eligible = set()
    for mid, _, _, record in candidates:
        expected = {*record["teams"], record["sheet"].legacy}
        if 740 in expected:
            # Both bad aliases must still be exactly the reviewed collision.
            # They are not used to select the destination.
            expected.add(707)
        if expected <= valid and claims[mid] & missing <= unclaimed:
            eligible.add(mid)
    return eligible, [sorted(teams.items()), sorted(links.items()), sorted(sealed.items()), blocks]


_WITNESSES = """
SELECT m.id,m.season_id,m.competition_season_id,m.match_date::text,m.home_team_id,m.away_team_id,
       m.home_team_name,m.away_team_name,m.home_score,m.away_score,m.archive_key,p.provider_key,
       m.source::text,c.side,c.from_team,c.to_team,c.from_key,c.to_key,c.correction,c.proof_sha256,m.xmin::text
FROM core.matches m
LEFT JOIN core.provider_ids p ON p.entity_type='match' AND p.provider='opta' AND p.entity_id=m.id AND p.is_current
LEFT JOIN core.team_side_corrections c ON c.match_id=m.id AND c.season_id=m.season_id
WHERE m.id=ANY(%s::integer[]) AND m.status='finished' AND m.date_unverified IS NULL
  AND NOT EXISTS (SELECT 1 FROM core.match_redirects r WHERE r.old_match_id=m.id OR r.match_id=m.id)
ORDER BY m.id,c.side
"""


def _witnesses(conn, lock):
    book = _book()["witnesses"]
    rows = conn.execute(_WITNESSES + (" FOR SHARE OF m" if lock else ""), (sorted(map(int, book)),)).fetchall()
    counts = Counter(r[0] for r in rows)
    verified = set()
    for row in rows:
        mid = row[0]
        expected = book[str(mid)]
        if counts[mid] != 1 or list(row[1:12]) != expected or row[12] != ("opta" if expected[-1] else "worldclub"):
            continue
        correction = ("home", 707, 740, "t_2fucJi", "t_32jSEF", "barcelona-740",
                      "9bcd100b0653f8f5aa4e1d67e92198a94fb8f717c908ffb6d17be76a1c7d830d")
        if row[13:-1] == (correction if mid == 725354 else (None,) * len(correction)):
            verified.add(mid)
    return verified, rows


# These five sheets are only goal lists. Reject modern facts, including
# non-FK team facts, before a club can change underneath them.
_TABLES = ("match_coverage", "shots", "lineups", "lineup_players", "team_heatmaps", "player_heatmaps",
           "player_match_stats", "team_match_stats", "player_match_half_stats", "match_momentum", "match_h2h",
           "team_match_advanced", "player_match_advanced", "pass_network_teams", "pass_network_edges",
           "pass_network_nodes", "player_physical_match",
           *(t for t in UNINDEXED_MIG188_TEAM_TABLES if t != "opta_lineup_details"))
# One indexed probe per fixture, stopping at the first positive fact.
_PROBES = " OR ".join(
    f"(SELECT true FROM core.{name} WHERE season_id=%(sid)s::smallint AND match_id=m.mid LIMIT 1)"
    for name in _TABLES)
_SCOPE = "SELECT m.mid FROM unnest(%(mids)s::int[]) m(mid) WHERE "
_DEPENDENTS = _SCOPE + _PROBES
_OTHER = _SCOPE + """(SELECT true FROM core.provider_ids WHERE entity_type='match' AND entity_id=m.mid LIMIT 1)
   OR """ + _PROBES


def _plan(conn, *, lock):
    book = _book()["matches"]
    ids = sorted(r["sheet"].mid for r in book.values())
    rows = conn.execute(sides._SHEETS + (" FOR UPDATE OF m FOR SHARE OF cs" if lock else ""), (ids,)).fetchall()
    held = Counter()
    candidates = []
    for row in rows:
        record = book.get(row[2])
        if not record or record["edition_id"] != row[4]:
            held["fixture"] += 1
            continue
        reason = sides._reason(row, record["sheet"], owners=record["teams"])
        if reason:
            held[reason] += 1
            continue
        candidates.append((row, record))

    owners, bindings = _owners(conn, candidates, lock) if candidates else (set(), [])
    witnesses, evidence = _witnesses(conn, lock) if candidates else (set(), [])
    seasons = defaultdict(list)
    for row, record in candidates:
        if row[0] not in owners or not set(record["witnesses"]) <= witnesses:
            held["identity"] += 1
        else:
            seasons[row[1]].append((row, record))
    changes, facts = [], []
    for season, group in sorted(seasons.items()):
        mids = [row[0] for row, _ in group]
        modern = {r[0] for r in conn.execute(_OTHER, {"sid": season, "mids": mids})}
        events = defaultdict(list)
        for event in conn.execute(sides._EVENTS + (" FOR UPDATE" if lock else ""), (season, mids)):
            events[event[0]].append(event[1:])
        for row, record in group:
            sheet = record["sheet"]
            if sheet.mid in modern or not sides._complete(sheet, events[sheet.mid]):
                held["events"] += 1
                continue
            h, a = record["teams"]
            targets = [h if actor == "h" else a for actor in sheet.beneficiaries]
            changes.append(sides.Patch(sheet.mid, season, row[2], sheet.legacy, h, a, sheet.home, sheet.away, targets))
            facts.append([row, events[sheet.mid]])
    changes.sort()
    report = dict(status="ok", matches=len(changes), goals=sum(len(p.teams) for p in changes),
                  known=held.pop("known", 0), held=dict(held), absent=len(book)-len(rows),
                  targets_sha256=sides._digest([[p.mid, p.key, p.home_id, p.away_id, p.teams] for p in changes]),
                  plan_sha256=sides._digest([_PROOF, changes, bindings, evidence, facts]))
    return report, changes


def repair(conn, *, dry_run=False, at_most=None, plan_sha256=None):
    return sides._repair(conn, _plan, 5, dry_run=dry_run, at_most=at_most, plan_sha256=plan_sha256)
