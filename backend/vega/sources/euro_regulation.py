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

from . import reviewed_cup_phases
from .reviewed_cup_phases import require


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


def _missing_regulation(key, old, row):
    require(all(old[field] == row[field] for field in ("home_score_ht", "away_score_ht")), key)
    pair = {field: row[field] for field in ("home_score_90", "away_score_90")}
    if any(old[field] != value for field, value in pair.items()):
        require(all(old[field] is None for field in pair), key)
        return pair


def replay(conn, year, rows, stored, digest, review):
    edition, old_digest, name = stored
    require(old_digest in (review["native_digest"], digest) and name == f"Euro {year}", year)
    return reviewed_cup_phases.apply(conn, edition, int(year) - 1, rows, review["matches"].keys(), _missing_regulation)
