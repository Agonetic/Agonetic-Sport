"""Publish sourced corrections to goal lists without guessing identities or rewriting the feed.

The reviewed input is the complete scoring sequence, not a lookup by minute.
Each row gives elapsed minute, period, scorer's side, provider player key,
printed name and optionally the reviewed decision. A name is never a link.
"""
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

from psycopg.types.json import Jsonb

from .ingest import _bump_matches_tx
from .native_identity import sealed_candidate_clubs
from .reviewed_own_goals import confirmed_owners
from ..sources.historical_league_results import Conflict, require
from ..sources.season_results import _digest


BOOK = Path(__file__).parents[1] / "sources/data/reviewed_goal_attributions.json"
PIN = "5bd30cf98b735f9070270376e1fc36734d8829d2b613aae17a73a84f1a6914f0"


def _annotations(sheet, teams, rows):
    require(len(rows) == len(sheet["goals"]) > 0, "changed goal count")
    decisions, repeated = {}, Counter()
    half, final = [0, 0], [0, 0]
    for row, original in zip(rows, sheet["goals"], strict=True):
        minute, period, side, player, text, *flag = original
        seq, stamp, phase, club, pid, key, own, penalty, intact = row
        require(intact and (stamp, phase) == (minute, period) and not penalty and
                period in ("first_half", "second_half") and side in (0, 1)
                and (not pid or player and player == key), "changed goal or scorer")
        require(text and len(text) <= 120 and text == text.strip() and text.isprintable()
                and flag in ([], ["own"], ["reported_once"], ["penalty"]), "invalid report")
        note = {}
        # The same public attribution under two *different* source identities
        # is displayed once without claiming either of their profiles.
        if flag == ["reported_once"]:
            require(player and pid and not own and club == teams[side], "changed repeated goal")
            group = minute, period, side, text
            repeated[group] += 1
            if repeated[group] > 1:
                decisions[str(seq)] = {"omit": True}
                continue
            note["name"] = text
        elif pid is None:
            note["name"] = text
        credited = 1 - side if flag == ["own"] else side
        require(club in (None, teams[side], teams[credited]) and (not own or flag == ["own"]),
                "unexpected beneficiary")
        if club != teams[credited]:
            note["team"] = teams[credited]
        if bool(own) != (flag == ["own"]):
            note["own"] = True
        if flag == ["penalty"]:
            note["penalty"] = True
        if note:
            decisions[str(seq)] = note
        final[credited] += 1
        if period == "first_half":
            half[credited] += 1
    require(all(n == 2 for n in repeated.values()) and half == sheet["half"] and final == sheet["score"],
            "unconfirmed sequence")
    return decisions


def _match(conn, sheet, mid, owners, sealed, lock):
    sid = sheet["season"]
    row = conn.execute("""
        SELECT s.competition_id,m.home_team_id,m.away_team_id,to_char(m.match_date,'YYYY-MM-DD'),
               m.home_score,m.away_score,m.home_score_ht,m.away_score_ht,m.revision
        FROM core.matches m JOIN core.competition_seasons s
          ON s.id=m.competition_season_id AND s.season_id=m.season_id
        JOIN core.competitions c ON c.id=s.competition_id AND c.kind='league'
        WHERE m.id=%s AND m.season_id=%s::smallint
        """ + (" FOR UPDATE OF m FOR SHARE OF s" if lock else ""), (mid, sid)).fetchone()
    require(row and row[0] == owners.get(("competition", sheet["competition"]))
            and list(row[3:-1]) == [sheet["date"], *sheet["score"], *sheet["half"]], "changed fixture")
    teams = row[1:3]
    for key, tid in zip(sheet["clubs"], teams, strict=True):
        require(owners.get(("team", key)) == tid or (key, tid) in sealed, "unconfirmed club")
    rows = conn.execute("""
        SELECT e.seq,e.minute,e.period::text,e.team_id,e.player_id,p.provider_key,e.is_own_goal,e.is_penalty,
               (e.player_name IS NULL AND e.related_player_id IS NULL AND e.score_home IS NULL
                AND e.score_away IS NULL AND e.minute_added IS NULL AND e.score_disagreement IS NOT TRUE
                AND player.merged_into IS NULL)
        FROM core.match_events e
        LEFT JOIN core.players player ON player.id=e.player_id
        LEFT JOIN core.provider_ids p ON p.entity_type='player' AND p.provider='opta'
          AND p.entity_id=e.player_id AND p.is_current
        WHERE e.season_id=%s::smallint AND e.match_id=%s AND e.event_type='goal' ORDER BY e.seq
        """ + (" FOR SHARE OF e" if lock else ""), (sid, mid)).fetchall()
    notes = _annotations(sheet, teams, rows)
    url = sheet["sources"][0]
    require(url.startswith("https://") and notes, "no attributable change")
    proof = conn.execute("SELECT core.goal_report_proof(%s::smallint,%s,%s,%s)",
                         (sid, mid, url, Jsonb(notes))).fetchone()[0]
    require(proof, "unconfirmed feed")
    saved = conn.execute("""SELECT source_url,adjustments,proof FROM core.match_goal_reports
                            WHERE season_id=%s::smallint AND match_id=%s""", (sid, mid)).fetchone()
    require(saved is None or saved == (url, notes, proof), "prior attribution changed")
    if saved is None:
        return (mid, url, notes, bytes(proof).hex(), row[-1])


def repair(conn, *, season, key, dry_run, at_most, plan_sha256):
    raw = BOOK.read_bytes()
    if hashlib.sha256(raw).hexdigest() != PIN:
        raise ValueError("unreviewed goal sources")
    book = [r for r in json.loads(raw) if r["season"] == season and (key is None or key == r["match"])]
    if (not book or len({s["match"] for s in book}) != len(book)
            or (dry_run and (at_most is not None or plan_sha256 is not None))
            or (not dry_run and (not 0 < (at_most or 0) <= len(book)
                                 or not re.fullmatch("[a-f0-9]{64}", plan_sha256 or "")))):
        return {"status": "invalid_scope"}
    try:
        with conn.transaction():
            if dry_run:
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            conn.execute("SET LOCAL lock_timeout='2s'")
            if not conn.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('vega_v2_panna_sync',0))").fetchone()[0]:
                return {"status": "busy"}
            keys = {(kind, value) for r in book for kind, value in (
                    ("competition", r["competition"]), ("match", r["match"]), *(("team", t) for t in r["clubs"]))}
            owners = confirmed_owners(conn, keys)
            sealed = sealed_candidate_clubs(conn) if any(k not in owners and k[0] == "team" for k in keys) else set()
            matches = {owners.get(("match", r["match"])): r for r in book}
            require(None not in matches and len(matches) == len(book), "unconfirmed match")
            plan = [entry for mid, r in sorted(matches.items())
                    if (entry := _match(conn, r, mid, owners, sealed, not dry_run))]
            digest = _digest([PIN, season, key, plan])
            counts = Counter(k for _, _, notes, *_ in plan for note in notes.values() for k in note)
            result = dict(status="ok", dry_run=dry_run, matches=len(plan), plan_sha256=digest, updated=0,
                          names=counts["name"], own=counts["own"], credits=counts["team"], copies=counts["omit"],
                          penalties=counts["penalty"])
            if dry_run:
                return result
            if digest != plan_sha256 or len(plan) > at_most:
                return result | {"status": "plan_changed"}
            for mid, url, notes, proof, _ in plan:
                conn.execute("""INSERT INTO core.match_goal_reports(season_id,match_id,source_url,adjustments,proof)
                                VALUES (%s,%s,%s,%s,%s)""", (season, mid, url, Jsonb(notes), bytes.fromhex(proof)))
            if plan:
                _bump_matches_tx(conn, {r[0] for r in plan}, calculate=set(), events=True)
            return result | {"updated": len(plan)}
    except Conflict as exc:
        return {"status": "conflict", "reason": str(exc), "updated": 0}
