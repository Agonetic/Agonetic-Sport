"""A cup tie that was drawn and never played, because the draw was put right (docs/audits/2026-12-28/FAILURE_MODES_MATCHES_WITHOUT_A_RESULT.md).

Opta's list keeps the tie of the first draw, to come or cancelled, beside the one that was played in its place: a club was shown
in two ties of one day. A club plays once a day in a cup, so the one it did not play goes, and the import does not create it
again (reconcile.reconcile_matches). Only in a country's cup, and only a tie that Opta alone gives: a cancelled friendly is a
fact, and a league match not played is played later."""

from datetime import datetime, timedelta, timezone
import json

from ..sources import snapshot
from .reconcile import _is_domestic_cup_comp, _mark_entities_changed

SETTLED = timedelta(days=3)  # after its day: the results of a round reach the list one by one
AT_MOST = 20  # ties in one night: two in the whole list of 28 December 2026
NEVER_PLAYED = ("not_started", "canceled")
# What the import itself writes on a match, played or not. It goes with it; anything else keeps the match (snapshot.remove).
OURS = ("core.match_coverage.match_id", "ops.family_provenance.match_id", "ops.resource_versions.resource_id")
_LOCK = "hashtextextended('vega_v2_panna_sync', 0)"


def settled(day, now=None):
    return day is not None and day <= (now or datetime.now(timezone.utc)).date() - SETTLED


def check_replacements(conn, keys, seen):
    """Count a withdrawn key once per import, excluding withdrawals already approved."""
    seen.update(keys)
    if len(seen) <= AT_MOST:
        return
    approved = conn.execute(
        """SELECT provider_key FROM ops.identity_corrected_keys
           WHERE entity_type='match' AND provider='opta' AND entity_id IS NULL AND provider_key=ANY(%s)""",
        (sorted(seen),),
    ).fetchall()
    seen.difference_update(key for key, in approved)
    if len(seen) > AT_MOST:
        raise ValueError(f"Too many replaced cup ties in the fixture list ({len(seen)} > {AT_MOST})")


def replaced(items, protected=()):
    """The Opta keys, among the fixtures of whole editions, of the ties that another one replaced."""
    played, reported, open_ties = set(), set(protected), []
    for item in items:
        if not _is_domestic_cup_comp(item["fx"]["competition"]) or not settled(item["mday"]):
            continue
        day = item["ed_id"], item["mday"]
        clubs = frozenset((item["htid"], item["atid"]))
        if item["status"] in ("finished", "awarded"):
            # Any report protects this pairing. Only a complete result can displace another one.
            reported.add((day, clubs))
            if None not in (item["hs"], item["as_"]):
                played.update((day, club) for club in clubs)
        elif item["status"] in NEVER_PLAYED and all(item[k] is None for k in ("hs", "as_", "hs_ht", "as_ht")):
            open_ties.append((item["opta_mid"], day, clubs))
    return {key for key, day, clubs in open_ties
            if (day, clubs) not in reported and any((day, club) in played for club in clubs)}


def _found(conn, *, check=None):
    """[(match, edition, its clubs)] of the ties to remove."""
    cups = [edition for edition, key in conn.execute(
        """SELECT cs.id, p.provider_key FROM core.competition_seasons cs JOIN core.provider_ids p
             ON p.entity_type = 'competition' AND p.provider = 'opta' AND p.is_current AND p.entity_id = cs.competition_id
           WHERE cs.archive_key IS NULL AND cs.cup_key IS NULL AND cs.season_id >= 2021""").fetchall() if _is_domestic_cup_comp(key)]
    # The second read is bounded by the small list that might leave.
    # Lock both the candidate and the result proving its replacement.
    live = " AND m.id=ANY(%s)" if check is not None else ""
    lock = " FOR SHARE" if check is not None else ""
    rows = conn.execute(
        f"""SELECT m.id, m.competition_season_id, m.home_team_id, m.away_team_id FROM core.matches m
           WHERE m.competition_season_id = ANY(%s) AND m.season_id >= 2021 AND m.source = 'opta' AND m.status::text = ANY(%s)
             AND m.match_date <= %s AND m.home_score IS NULL AND m.away_score IS NULL
             AND m.home_score_ht IS NULL AND m.away_score_ht IS NULL
             AND m.home_score_90 IS NULL AND m.away_score_90 IS NULL
             AND m.home_score_et IS NULL AND m.away_score_et IS NULL
             AND m.home_penalty_score IS NULL AND m.away_penalty_score IS NULL AND m.first_finished_at IS NULL
             AND EXISTS (SELECT 1 FROM core.provider_ids k WHERE k.entity_type='match' AND k.provider='opta'
                         AND k.entity_id=m.id AND k.is_current)
             {live}
             AND EXISTS (SELECT 1 FROM core.matches p WHERE p.competition_season_id = m.competition_season_id AND p.season_id = m.season_id AND p.match_date = m.match_date
                         AND p.status IN ('finished', 'awarded') AND p.home_score IS NOT NULL AND p.away_score IS NOT NULL
                         AND (p.home_team_id IN (m.home_team_id, m.away_team_id) OR p.away_team_id IN (m.home_team_id, m.away_team_id)){lock})
             AND NOT EXISTS (SELECT 1 FROM core.matches p WHERE p.competition_season_id = m.competition_season_id AND p.season_id = m.season_id AND p.match_date = m.match_date
                             AND p.status IN ('finished', 'awarded') AND p.home_team_id IN (m.home_team_id, m.away_team_id) AND p.away_team_id IN (m.home_team_id, m.away_team_id))
           ORDER BY m.id {"FOR UPDATE" if check is not None else ""}""",
        (cups, list(NEVER_PLAYED), datetime.now(timezone.utc).date() - SETTLED, *([check] if check is not None else []))).fetchall()
    return rows


def _registration_holds(conn, rows):
    """Only a live registration for the draw's own current Opta key is its import receipt."""
    if not rows:
        return set()
    # snapshot.remove checks all these keys again under lock, including the former aliases it deletes.
    owners = {key: row["id"] for row in rows.values() for provider, key, _ in row["keys"] if provider == "opta"}
    held = set()
    for mid, provider, key, active in conn.execute(
        """SELECT n.entity_id, n.provider, n.provider_key, n.retired_at IS NULL AND k.is_current AND NOT k.withheld
           FROM ops.native_identity_additions n
           LEFT JOIN ops.identity_live_keys k USING (entity_type, provider, provider_key, entity_id)
           WHERE n.entity_type='match' AND (n.entity_id=ANY(%s) OR (n.provider='opta' AND n.provider_key=ANY(%s)))""",
        (sorted(set(owners.values())), sorted(owners)),
    ):
        if provider == "opta" and active and key in rows and rows[key]["id"] == mid:
            continue
        held.add(mid)
        if provider == "opta" and key in owners:
            held.add(owners[key])
    return held


def settle_replaced_ties(conn, *, dry_run=False):
    """Remove them. `held`: those another source or another fact keeps, and which. More than AT_MOST: `too_many`, nothing goes."""
    if not dry_run and not conn.execute(f"SELECT pg_try_advisory_lock({_LOCK})").fetchone()[0]:
        return {"status": "locked", "dry_run": False, "found": 0, "removed": 0, "matches": [], "held": []}
    try:
        with conn.transaction():
            found = _found(conn)
            done = {"status": "too_many" if len(found) > AT_MOST else "ok", "dry_run": dry_run, "found": len(found), "removed": 0,
                    "matches": [match for match, *_ in found], "held": []}
            if not found or len(found) > AT_MOST:
                return done
            # Their keys go with them on purpose. Recorded as an approved correction (251), or every later import stops on a sealed
            # key that is gone (identity_guard.require_preserved).
            rows, held = snapshot.of_matches(conn, "opta", done["matches"]), {}
            if not dry_run:
                # The same-pair veto can change on a third match. Serialize the recheck with both fixture writers.
                for edition in sorted({row[1] for row in found}):
                    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"fixture_ed:{edition}",))
                conn.execute("SELECT set_config('vega.identity_correction', 'replaced-ties', true)")
                live = set(_found(conn, check=done["matches"]))
                eligible = {row[0] for row in found if row in live}
                rows = {k: m for k, m in rows.items() if m["id"] in eligible}
            # A receipt for this very draw is part of it. A receipt for
            # any other source or family remains an independent reason to hold.
            other = {mid for mid, in conn.execute(
                """SELECT DISTINCT match_id FROM ops.match_observations WHERE match_id=ANY(%s)
                   AND (provider<>'opta' OR family<>'summary')""", (done["matches"],))}
            registered = _registration_holds(conn, rows)
            for key, row in rows.items():
                if row["id"] in other:
                    held[key] = ("MATCH_HAS_DEPENDENTS", "another observation")
                elif row["id"] in registered:
                    held[key] = ("MATCH_HAS_DEPENDENTS", "ops.native_identity_additions.entity_id")
            done["removed"] = snapshot.remove(
                conn, "opta", {key:row for key,row in rows.items() if key not in held}, (), held=held,
                follows=(*OURS, "ops.match_observations.match_id", "ops.native_identity_additions.entity_id"),
                own_fields=True, dry_run=dry_run)

            done["held"] = [{"match": rows[key]["id"], "why": why[0], "by": why[1].rsplit(" is held by ", 1)[-1]} for key, why in sorted(held.items())]
            unseen = set(done["matches"]) - {m["id"] for m in rows.values()}
            done["held"].extend({"match": mid, "why": "MATCH_CHANGED", "by": "calendar"} for mid in sorted(unseen))
            if dry_run or not done["removed"]:
                return done
            removed = {m["id"] for key, m in rows.items() if key not in held}
            gone = [row for row in found if row[0] in removed]
            conn.execute("DELETE FROM ops.family_provenance WHERE match_id = ANY(%s)", ([row[0] for row in gone],))
            conn.execute("DELETE FROM ops.match_observations WHERE provider='opta' AND family='summary' AND match_id=ANY(%s)",
                         (sorted(removed),))
            # No result changed. Replacing a draw must not rebuild a table
            # whose other matches may be missing from the archive.
            _mark_entities_changed(
                conn, {row[1] for row in gone}, {club for row in gone for club in row[2:]}, set(), rebuild=set(),
            )
            return done
    finally:
        if not dry_run:
            conn.execute(f"SELECT pg_advisory_unlock({_LOCK})")


def after_import(conn, result):
    """The import is over and its session may remove keys again. What fails here is counted; what the import wrote stays."""
    try:
        done = settle_replaced_ties(conn)
        print(json.dumps({"event": "replaced_ties", **done}, default=str), flush=True)
        result["replaced_ties"] = {k: done[k] for k in ("status", "found", "removed")} | {"held": len(done["held"])}
        if done["status"] == "too_many":
            result["errors"], result["status"] = result.get("errors", 0) + 1, "partial"
    except Exception as error:
        print(json.dumps({"event": "replaced_ties_error", "error_code": type(error).__name__.upper()[:60], "detail": str(error)[:300]}), flush=True)
        result["errors"], result["status"] = result.get("errors", 0) + 1, "partial"
