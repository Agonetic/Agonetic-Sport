"""Reviewed regulation scores for the historical OpenFootball Euro files.

The files give the played total and shoot-out, but omit the score at 90.
Bind each review to the entire pinned projection and its exact match key.
An existing edition may gain only a missing pair. In particular a replay
must never run the general team naming or fixture replacement path.
"""
from functools import cache
import json
from pathlib import Path
import re

from . import SourceError, snapshot


def require(condition, label):
    if not condition:
        raise SourceError("PERIODS_CONFLICT", f"{label}: Euro evidence or stored edition changed")


def _distinct(pairs):
    values = dict(pairs)
    require(len(values) == len(pairs), "duplicate review key")
    return values


@cache
def reviews():
    path = Path(__file__).parent / "data/reviewed_euro_regulation.json"
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_distinct)


def supplement(year, body, rows, digest, review):
    """Check all native observations before filling any gaps, including on first import."""
    source = body.get("source") or {}
    require(source.get("url") == "https://github.com/openfootball/euro" and body.get("season") == year
            and re.fullmatch(r"https://raw\.githubusercontent\.com/openfootball/euro/[0-9a-f]{40}/" + year
                             + r"--[a-z-]+/euro\.txt", review["source"])
            and digest == review["native_digest"] and len(body["matches"]) == len(rows), year)
    facts = review["matches"]
    require(facts and {key for key, row in rows if row["home_score_et"] is not None} == facts.keys(), year)
    result = []
    for key, row in rows:
        if key in facts:
            proof = facts[key]
            ft, et = proof["ft"], proof["et"]
            require(row["status"] == "finished" and row["home_score_90"] is None and row["away_score_90"] is None
                    and et == [row["home_score_et"], row["away_score_et"]]
                    and [row["home_penalty_score"], row["away_penalty_score"]] == (proof["p"] or [None, None])
                    and len(ft) == 2 and ft[0] == ft[1]
                    and all(type(n) is int and 0 <= n <= final for n, final in zip(ft, et))
                    and proof["review"] and any(u.startswith("https://www.uefa.com/") for u in proof["urls"])
                    and any(u.startswith(("https://rsssf.org/", "https://www.rsssf.org/")) for u in proof["urls"]), key)
            row = dict(row, home_score_90=ft[0], away_score_90=ft[1])
        result.append((key, row))
    return result


# At most the extra-time matches of one edition. The historical team spellings
# can differ from today's display names. Resolve the actual OpenFootball keys.
_ELIGIBLE = """
SELECT m.id,r.name
FROM core.matches m
JOIN core.rounds r ON r.competition_season_id=m.competition_season_id AND r.id=m.round_id
JOIN core.provider_ids h ON h.entity_type='team' AND h.provider='openfootball'
    AND h.provider_key='name:'||m.home_team_name AND h.is_current AND h.entity_id=m.home_team_id
JOIN core.provider_ids a ON a.entity_type='team' AND a.provider='openfootball'
    AND a.provider_key='name:'||m.away_team_name AND a.is_current AND a.entity_id=m.away_team_id
WHERE m.id=ANY(%s) AND m.season_id=%s AND m.competition_season_id=%s
  AND m.home_team_id<>m.away_team_id AND m.archive_key IS NULL AND m.computed_shootout IS NULL
  AND NOT coalesce(m.date_unverified,false) AND NOT coalesce(m.decided_on_penalties,false)
  AND NOT EXISTS (SELECT 1 FROM core.match_redirects WHERE match_id=m.id OR old_match_id=m.id)
  AND NOT EXISTS (SELECT 1 FROM core.match_score_selections WHERE match_id=m.id)
  AND NOT EXISTS (SELECT 1 FROM core.archive_match_attestations WHERE match_id=m.id AND season_id=m.season_id)
  AND NOT EXISTS (SELECT 1 FROM core.team_side_corrections WHERE match_id=m.id)
  AND NOT EXISTS (SELECT 1 FROM ops.family_provenance WHERE match_id=m.id AND family='summary')
ORDER BY m.id FOR UPDATE OF m FOR SHARE OF h,a,r
"""


def replay(conn, year, rows, stored, digest, review):
    """Under the collector's edition lock, validate all candidates before the first write."""
    edition, old_digest, name = stored
    require(old_digest in (review["native_digest"], digest) and name == f"Euro {year}", year)
    before = snapshot.stored(conn, "openfootball", edition)
    require(before.keys() == {key for key, _ in rows}, year)
    changes, rounds = {}, {}
    for key, row in rows:
        if key not in review["matches"]:
            continue
        old = before[key]
        require(old["keys"] == [["openfootball", key, True]] and old["source"] == "openfootball"
                and old["status"] == "finished" and old["match_date"] == row["date"]
                and old["home_team_name"] == row["home"] and old["away_team_name"] == row["away"]
                and old["archive_position"] == row["position"] and old["match_number"] == row["number"]
                and old["group_name"] == row["group"] and old["is_neutral"] == row["is_neutral"]
                and all(old[side + part] == row[side + part] for side in ("home", "away")
                        for part in ("_score", "_score_et", "_score_ht", "_penalty_score")), key)
        pair = {field: row[field] for field in ("home_score_90", "away_score_90")}
        if any(old[field] != value for field, value in pair.items()):
            require(all(old[field] is None for field in pair), key)
            changes[key] = pair
        rounds[old["id"]] = row["round"]
    if changes:
        locked = conn.execute(_ELIGIBLE, (sorted(rounds), int(year) - 1, edition)).fetchall()
        require(dict(locked) == rounds, year)
        for key, pair in changes.items():
            snapshot.write(conn, "openfootball", key, pair, before[key])
    return len(changes)
