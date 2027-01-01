"""Replay the reviewed periods of an existing OpenFootball cup, never its clubs or fixture list."""
from . import SourceError, snapshot


def require(condition, label):
    if not condition:
        raise SourceError("PERIODS_CONFLICT", f"{label}: cup evidence or stored edition changed")


# Historical spellings can differ from today's display names. Resolve the actual keys.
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


def apply(conn, edition, season_id, rows, expected_keys, amendments):
    """Validate identities, periods and owners under the edition lock before touching any match."""
    before = snapshot.stored(conn, "openfootball", edition)
    require(before.keys() == {key for key, _ in rows} and expected_keys <= before.keys(), edition)
    changes, rounds = {}, {}
    for key, row in rows:
        if key not in expected_keys:
            continue
        old = before[key]
        require(old["keys"] == [["openfootball", key, True]] and old["source"] == "openfootball"
                and old["status"] == row["status"] == "finished" and old["match_date"] == row["date"]
                and old["home_team_name"] == row["home"] and old["away_team_name"] == row["away"]
                and old["archive_position"] == row["position"] and old["match_number"] == row["number"]
                and old["group_name"] == row["group"] and old["is_neutral"] == row["is_neutral"]
                and all(old[side + part] == row[side + part] for side in ("home", "away")
                        for part in ("_score", "_score_et", "_penalty_score")), key)
        change = amendments(key, old, row)
        if change:
            changes[key] = change
        rounds[old["id"]] = row["round"]
    if changes:
        locked = conn.execute(_ELIGIBLE, (sorted(rounds), season_id, edition)).fetchall()
        require(dict(locked) == rounds, edition)
        for key, fields in changes.items():
            snapshot.write(conn, "openfootball", key, fields, before[key])
    return len(changes)


# Reviewed historical correction. Reader 2 (85567cb42) used the aet total for both scores
# and discarded the bracketed scores. Bind both projections, including every other match.
# https://github.com/openfootball/club-worldcup/blob/6945803d422f08f45fc8f517198297bc71393f92/2021/clubworldcup.txt
# https://www.chelseafc.com/en/news/article/match-report--chelsea-vs-palmeiras
LEGACY_EDITION = ("open-cups:club-world-cup:2021", "7f05223c0bd1706c04a0ee429fcc1976f33eb30d87b52a393a93fb0331095eb8")
_CORRECTED = "80dccec2e791ce6aaeba9222a0768a8004f7e9d6572f0a0beeab3b42dfa66625"
_FINAL = "club-world-cup:2021:2022-02-12|Chelsea FC (ENG)|Palmeiras (BRA)|"


def _legacy_periods(key, old, row):
    change = {}
    for side in ("home", "away"):
        half = side + "_score_ht"
        require(old[half] is None and row[half] is not None, key)
        change[half] = row[half]
        regulation = side + "_score_90"
        require(old[regulation] == row[side + "_score_et"], key)
        if key == _FINAL:
            change[regulation] = row[regulation]
        else:
            require(old[regulation] == row[regulation], key)
    return change


def repair_legacy(conn, stored, season_id, body, rows, digest):
    require(digest == _CORRECTED and stored[2] == body["name"] and body.get("season") == "2021"
            and (body.get("source") or {}).get("url") == "https://github.com/openfootball/club-worldcup"
            and len(rows) == len(body["matches"]), _FINAL)
    # snapshot.stored only sees active keys. An additional unbound parent also invalidates the review.
    parents = conn.execute("""SELECT id FROM core.matches WHERE competition_season_id=%s
                              ORDER BY id LIMIT %s FOR UPDATE""", (stored[0], len(rows) + 1)).fetchall()
    require(len(parents) == len(rows), _FINAL)
    return apply(conn, stored[0], season_id, rows, dict(rows).keys(), _legacy_periods)
