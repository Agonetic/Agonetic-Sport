"""An edition's table can corroborate an individual result but cannot prove who played whom.

Only a reviewed match sheet can supply the teams, date and scores. The decision must still
match both teams' complete outstanding records, not just their number of games.
"""
from datetime import date, datetime, timedelta
import json
from pathlib import Path

from . import snapshot
from ..store import Store

REVIEWS = {(row["league"], row["season"]): row for row in json.loads(
    (Path(__file__).parent / "data" / "reviewed_league_results.json").read_text())}
RESULTS = ("played", "won", "drawn", "lost", "goals_for", "goals_against")


def _owners(conn, edition, review):
    """Only undisputed current identities that are actually in the edition."""
    keys = {sheet[side] for sheet in review["sheets"] for side in ("home", "away")}
    keys.update(row[0] for row in review.get("order", {}).get("clubs", ()))
    return dict(conn.execute("""
        SELECT p.provider_key,p.entity_id FROM core.provider_ids p
        JOIN ops.identity_live_keys k USING (entity_type,provider,provider_key,entity_id)
        JOIN core.team_seasons ts ON ts.team_id=p.entity_id AND ts.competition_season_id=%s
        WHERE p.entity_type='team' AND p.provider=%s AND p.provider_key=ANY(%s) AND p.is_current
          AND NOT k.withheld
        ORDER BY p.entity_id FOR SHARE OF p,ts""", (edition, review["provider"], sorted(keys))).fetchall())


def _supports(row, counted, gf, ga):
    if counted is None:
        return False
    extra = (1, int(gf > ga), int(gf == ga), int(gf < ga), gf, ga)
    return all(row[field] == value + delta for field, value, delta in zip(RESULTS, counted, extra))


def _meeting(conn, edition, home, away, day, provider, match, *, lock=True):
    """Refuse a second copy even if the date or team order differs slightly."""
    return conn.execute("""
        SELECT m.id, m.match_date, m.home_team_id, m.away_team_id, m.status::text,
               m.home_score, m.away_score, m.home_score_ht, m.away_score_ht,
               EXISTS (SELECT 1 FROM ops.identity_live_keys p
                       WHERE p.entity_type='match' AND p.provider=%s AND p.provider_key=%s AND p.is_current AND p.entity_id=m.id
                         AND NOT p.withheld) AS identified
        FROM core.matches m WHERE m.competition_season_id=%s
          AND ((m.home_team_id=ANY(%s) AND m.away_team_id=ANY(%s)
                AND (m.match_date IS NULL OR m.match_date BETWEEN %s AND %s))
            OR (m.match_date=%s AND (m.home_team_id=ANY(%s) OR m.away_team_id=ANY(%s))))
        ORDER BY m.id""" + (" FOR UPDATE OF m" if lock else ""),
        (provider, match, edition, [home, away], [home, away], day - timedelta(days=45), day + timedelta(days=45),
         day, [home, away], [home, away])).fetchall()


def _record(conn, edition, year, home, away, sheet, now, existing):
    """Retain the public address for an existing fixture. Do not invent an Opta key."""
    kickoff = datetime.fromisoformat(sheet["kickoff"])
    key = "league-sheet:" + sheet["evidence"]
    h, a = sheet["score"]
    hht, aht = sheet["halftime"]
    # A withheld report may have no binding yet, so it cannot appear in identity_live_keys.
    if kickoff >= now or conn.execute("""
            SELECT 1 FROM core.provider_ids WHERE entity_type='match' AND provider='vega'
            AND (provider_key=%s OR entity_id=%s)
            UNION ALL SELECT 1 FROM ops.identity_guard_blocks WHERE entity_type='match'
            AND provider='vega' AND provider_key=%s
            UNION ALL SELECT 1 FROM ops.identity_review WHERE entity_type='match'
            AND provider='vega' AND provider_key=%s AND status='ignored' LIMIT 1""", (key, existing, key, key)).fetchone():
        return None
    if existing is None:
        values = dict(competition_season_id=edition, season_id=year, source="vega", match_date=kickoff.date(),
                      kickoff_at=kickoff, home_team_id=home, away_team_id=away, home_score=h, away_score=a,
                      home_score_ht=hht, away_score_ht=aht, status="finished", first_finished_at=now)
        mid, _ = snapshot.write(conn, "vega", key, values, None)
        conn.execute("INSERT INTO core.match_coverage(season_id,match_id) VALUES (%s,%s) ON CONFLICT DO NOTHING", (year, mid))
    else:
        mid = existing
        changed = conn.execute("""
            UPDATE core.matches SET status='finished', home_score=%s, away_score=%s, home_score_ht=%s, away_score_ht=%s,
                kickoff_at=%s, first_finished_at=%s, source='vega', updated_at=now(), revision=revision+1
            WHERE id=%s AND source='pitchapi' AND first_finished_at IS NULL AND (kickoff_at IS NULL OR kickoff_at=%s)
              AND home_score_90 IS NULL AND away_score_90 IS NULL AND home_penalty_score IS NULL AND away_penalty_score IS NULL
              AND home_score_et IS NULL AND away_score_et IS NULL
              AND NOT EXISTS (SELECT 1 FROM core.match_score_selections WHERE match_id=%s)
            RETURNING id""", (h, a, hht, aht, kickoff, now, mid, kickoff, mid)).fetchone()
        if not changed:
            return None
        conn.execute("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                        VALUES ('match','vega',%s,%s)""", (key, mid))
    return mid


def _restore_order(rows, order, owners):
    """Only for the exact tied block on the published league table. A new match retires this evidence."""
    if not order:
        return
    clubs = order["clubs"]
    ids = [owners.get(row[0]) for row in clubs]
    if set(ids) != {t for t, r in rows.items() if r["points"] == clubs[0][-1]}:
        return
    if any([rows[t][field] for field in (*RESULTS, "points")] != facts[1:] for t, facts in zip(ids, clubs)):
        return
    for tid, position in zip(ids, sorted(rows[t]["position"] for t in ids)):
        rows[tid]["position"] = position


def reconcile(conn, edition, year, review, fresh, counted, now):
    """Called under both the edition and publication locks, within the accepted table's transaction."""
    if any(slot is not None for slot, team in fresh):
        return
    rows = {team: row for (_, team), row in fresh.items()}
    complete_order = {r["position"] for r in rows.values()} == set(range(1, len(rows) + 1))
    owners = _owners(conn, edition, review)
    changed, reorder = [], False
    for sheet in review["sheets"]:
        h, a = owners.get(sheet["home"]), owners.get(sheet["away"])
        x, y = sheet["score"]
        if h == a or h not in rows or a not in rows:
            continue
        if not (_supports(rows[h], counted.get(h), x, y) and _supports(rows[a], counted.get(a), y, x)):
            continue
        day = date.fromisoformat((sheet.get("kickoff") or sheet["date"])[:10])
        seen = _meeting(conn, edition, h, a, day, review["provider"], sheet.get("match"))
        decision = sheet["decision"]
        mid = None
        if decision == "missing":
            if seen:
                continue
        else:
            if len(seen) != 1 or seen[0][1:4] != (day, h, a) or not seen[0][-1]:
                continue
            mid, _, _, _, status, gf, ga, hf, ha, _ = seen[0]
            if decision == "unplayed":
                if status != "not_started" or (gf, ga) != (None, None):
                    continue
                if any(old is not None and old != score for old, score in zip((hf, ha), sheet["halftime"])):
                    continue
            else:
                duplicate = decision == "duplicate" and (status, gf, ga) == ("finished", x, y)
                replay = decision == "replay" and (status, gf, ga) == ("postponed", None, None)
                if not (duplicate or replay):
                    continue
                for team, goals, against in ((h, x, y), (a, y, x)):
                    rows[team].update(zip(RESULTS, counted[team]))
                    # Keep any deductions. Only the points earned in the disputed game come off.
                    rows[team]["points"] -= 3 * int(goals > against) + int(goals == against)
                reorder = True
                continue
        # Reviewed withdrawals can be applied without ranking unrelated tied clubs.
        # Keep the stronger proof for recording a new result.
        if not complete_order:
            continue
        mid = _record(conn, edition, year, h, a, sheet, now, mid)
        if mid is not None:
            changed.append((mid, h, a))
    if changed:
        store = Store(conn)
        for mid, h, a in changed:
            store._dirty(mid, edition, [(None, h), (None, a)])
        store._flush_dirty_scopes()
        store._flush_versions()
        counted.update({team: tuple(results) for team, results in conn.execute(
            "SELECT team_id, results FROM core.table_results(%s)", (edition,))})
    if reorder:
        ranks = {}
        for i, row in enumerate(sorted(rows.values(), key=lambda r: (-r["points"], r["position"])), 1):
            row["position"] = ranks.setdefault((row["points"], row["position"]), i)
    if complete_order:
        _restore_order(rows, review.get("order"), owners)
