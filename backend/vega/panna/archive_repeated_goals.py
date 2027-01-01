"""Reconcile reviewed historical scores with their complete goal sheets.

Identical minutes alone are never evidence. Only a reviewed sequence identifies
the copies. The stored plan retains every original row, including the seven
redundant observations, and its receipt retains the entire published result.
"""
from collections import Counter, defaultdict
from functools import cache
import hashlib
import json
import re

import psycopg

from . import archive_plans, archive_sides as sides
from .archive_club_proof import _OTHER
from .archive_decisions import _CONTEXT
from .archive_goal_pairs import _EXTRA
from .archive_regulation import _BY_ID
from .missing_shot_periods import _LOCK


BOOK = sides.BOOK.with_name("reviewed_archive_repeated_goals.json")
_PROOF = "803ec1aee41861fe4dff37c72529f12db81b04896772d9ff2688d3cbc9656e16"


@cache
def _book():
    raw = BOOK.read_bytes()
    if hashlib.sha256(raw).hexdigest() != _PROOF:
        raise ValueError("unreviewed archive goal sequence")
    book = json.loads(raw)
    mids = set()
    for sheet in book["sheets"].values():
        goals, keep = sheet["goals"], sheet["keep"]
        retained = {(goals[i][2], goals[i][3]) for i in keep}
        scores = [0, 0]
        final = [0, 0]
        for i, (_, minute, name, side, home, away) in enumerate(goals):
            pos = ("h", "a").index(side)
            scores[pos] += 1
            if (not minute.isdigit() or not re.fullmatch("[0-9a-f]{64}", name)
                    or scores != [home, away] or (name, side) not in retained):
                raise ValueError("unverified scorer or progression")
            if i in keep:
                final[pos] += 1
        if (sheet["mid"] in mids or sheet["clubs"][0][0] == sheet["clubs"][1][0]
                or sheet["file"] not in book["files"] or not sheet["urls"]
                or not keep or keep != sorted(set(keep)) or keep[0] < 0
                or final != sheet["final"] or (sheet["shootout"] and final[0] != final[1])):
            raise ValueError("inconsistent archive goal decision")
        mids.add(sheet["mid"])
    return book["sheets"]


def protected_keys():
    return _book().keys()


def _owners(sheet, links):
    for tid, label, name, opta in sheet["clubs"]:
        alias = sides._alias(sheet["country"], label)
        if (alias, tid, opta is None, name, "vega") not in links:
            return False
        if opta and (opta, tid, True, name, "opta") not in links:
            return False
    return True


def _header(key, sheet, known):
    home, away = sheet["clubs"]
    score = sheet["final"] if known else sheet["score"]
    shootout = sheet["shootout"]
    direct = known and shootout
    unknown = [None, None]
    return [sheet["mid"], sheet["revision"] + int(known), sheet["season"], sheet["edition_id"], key,
            home[0], away[0], *unknown, *(score if direct else unknown), "finished", sheet["source"],
            sheet["edition"], sheet["date"], home[1], away[1], *score, *unknown, *(direct or unknown),
            None, True if shootout else None, False]


def _enriched(match):
    # A new owner or a computed phase must not become eligible simply
    # because the originally reviewed score is still displayed.
    return any(match[field] is not None for field in (
        "computed_extra_time", "group_name", "has_playoff", "kickoff_at", "leg", "match_number",
        "referee_id", "venue_id", "attendance", "first_finished_at",
    ))


def _events(sheet, rows, known):
    goals = sheet["goals"]
    positions = sheet["keep"] if known else range(len(goals))
    if len(positions) != len(rows):
        return False
    score = [0, 0]
    for seq, (idx, event) in enumerate(zip(positions, rows)):
        _, clock, name, side, _, _ = goals[idx]
        pos = int(side == "a")
        score[pos] += 1
        if (event["seq"] != seq or event["source_minute"] != clock or event["minute"] != int(clock)
                or event["event_type"] != "goal" or not event["player_name"]
                or hashlib.sha256(event["player_name"].encode()).hexdigest() != name
                or event["team_id"] != sheet["clubs"][pos][0]
                or [event["score_home"], event["score_away"]] != score
                or event["score_disagreement"] is not (None if known else sheet["disagreement"])
                or any(event[field] is not None for field in
                       ("player_id", "related_player_id", "is_own_goal", "is_penalty", "minute_added", "period"))):
            return False
    return True


def _retained(sheet):
    score = [0, 0]
    for idx in sheet["keep"]:
        score[int(sheet["goals"][idx][3] == "a")] += 1
        yield idx, score.copy()


def _result(sheet):
    home, away = sheet["final"]
    fields = dict(home_score=home, away_score=away)
    if shootout := sheet["shootout"]:
        fields.update(home_score_90=home, away_score_90=away,
                      home_penalty_score=shootout[0], away_penalty_score=shootout[1])
    return fields


def displaced_keys(season, matches, *, linked=None):
    """A changed ordinal or attachment cannot bypass the reviewed key.

    These hints may hold a possible copy. Only a full input seal can
    authorize a first import, and only the original key can carry it.
    """
    fixtures, goals, sequences = {}, {}, {}
    for key, sheet in (_book() | (linked or {})).items():
        signatures = tuple((time, actor, home, away) for _, time, actor, _, home, away in sheet["goals"])
        sequences[sheet["file"], signatures] = key
        if sheet["season"] != season:
            continue
        home, away = sheet["clubs"]
        for h in home[1:3]:
            for a in away[1:3]:
                pair = frozenset((sides.normalize(h), sides.normalize(a)))
                fixtures[sheet["date"], sheet["edition"], pair] = key
        for line, clock, actor, *_ in sheet["goals"]:
            goals[sheet["file"], line, sheet["date"]] = (clock, actor, key)
    held = set()
    days = {day for day, _, _ in fixtures}
    files = {f for f, _ in sequences}
    for m in matches:
        events = m.get("goals") or ()
        if events and events[0].get("sourceFile") in files:
            file = events[0]["sourceFile"]
            signature = tuple((str(g.get("minute")), hashlib.sha256((g.get("player") or "").encode()).hexdigest(),
                               *(g.get("score") or ())) for g in events if g.get("sourceFile") == file)
            owner = sequences.get((file, signature))
            if owner and owner != m["key"]:
                held.add(m["key"])
                continue
        if m.get("date") in days:
            pair = frozenset(sides.normalize(m.get(k) or "") for k in ("team1", "team2"))
            owner = fixtures.get((m["date"], m["competitionId"], pair))
            if owner and owner != m["key"]:
                held.add(m["key"])
        for event in m.get("goals") or ():
            proof = goals.get((event.get("sourceFile"), event.get("sourceRow"), event.get("date")))
            if (proof and proof[2] != m["key"] and proof[0] == event.get("minute")
                    and proof[1] == hashlib.sha256((event.get("player") or "").encode()).hexdigest()):
                held.add(m["key"])
                break
    return held


def _disputed(conn, aliases):
    return {key for key, in conn.execute(
        """SELECT provider_key FROM ops.identity_guard_blocks WHERE entity_type='team'
           AND provider='vega' AND provider_key=ANY(%s::text[])""", (sorted(aliases),))}


def missing_club_claims(loader, matches):
    """Keep ordinary fixtures from recreating a retired or disputed alias as a new club."""
    from .archive_club_proof import _REGISTRY

    pending = {m["key"]: {sides._alias(m.get("country"), m[field]) for field in ("team1", "team2") if m.get(field)}
               for m in matches if not m.get("held") and not m.get("sides")}
    aliases = set().union(*pending.values())
    if not aliases:
        return set()
    existing = {key for key, in loader.conn.execute(
        """SELECT provider_key FROM core.provider_ids WHERE entity_type='team'
           AND provider='vega' AND provider_key=ANY(%s::text[])""", (sorted(aliases),))}
    missing = sorted(aliases - existing)
    if not missing:
        return set()
    blocked = _disputed(loader.conn, missing)
    for _, key, owner, _, correction, _, _, conflict, linked in loader.conn.execute(
            _REGISTRY, (["vega"] * len(missing), missing)):
        if owner is not None or correction or conflict or linked is not None:
            blocked.add(key)
    return {key for key, teams in pending.items() if not teams.isdisjoint(blocked)}


def clear_owners(loader, season, keys, aliases, lock):
    """Local aliases must be distinct, usable and free from retired or disputed claims."""
    from .archive_club_proof import _REGISTRY

    if loader.conn.execute("""
            SELECT 1 FROM ops.archive_removals WHERE season_id=%s AND kind='match'
            AND archive_key=ANY(%s::text[]) LIMIT 1""", (season, list(keys))).fetchone():
        return False
    existing = {k: owner for k in aliases if (owner := loader._key("team", k)) is not None}
    if len(set(existing.values())) != len(existing) or _disputed(loader.conn, aliases):
        return False
    # Missing is not synonymous with new. A removed alias can retain a
    # baseline, a correction or a disputed claim without a live binding.
    for _, key, owner, current, correction, _, _, blocked, linked in loader.conn.execute(
            _REGISTRY, (["vega"] * len(aliases), sorted(aliases))):
        if (correction or blocked or linked is not None
                or owner is not None and (not current or owner != existing.get(key))):
            return False
    if existing:
        links = loader.conn.execute(sides._LINKS + (" FOR SHARE OF p,t" if lock else ""),
                                    (sorted(existing.values()),))
        valid = {key for key, owner, current, name, source, _, _, blocked in links
                 if source == "vega" and current and not blocked and existing.get(key) == owner
                 and name in aliases[key]}
        if valid != existing.keys():
            return False
    return True


def first_import(loader, season, edition, match, row, provider, lock, *, linked=None):
    """Project a verified raw sheet only into an empty archive season.

    The seal includes the edition, original header, club order, every goal
    and its source coordinates. IDs from an existing database are not
    portable. Check any local bindings before the normal loader creates sides.
    """
    sheet = linked if linked is not None else _book()[match["key"]]
    if (season != sheet["season"] or provider != sheet["source"]
            or sides._digest([edition, match]) != sheet["input_sha256"]):
        return
    aliases = {sides._alias(sheet["country"], label): (label, name) for _, label, name, _ in sheet["clubs"]}
    if len(aliases) != 2 or not clear_owners(loader, season, [match["key"]], aliases, lock):
        return
    if linked is not None:
        # A fresh database has no independently verified provider references.
        # It may import the sealed raw sheet but cannot add its missing goal.
        return match, row
    goals = [match["goals"][i] | dict(score=score, scoreDisagreement=False) for i, score in _retained(sheet)]
    return match | dict(goals=goals, score=sheet["final"].copy()), row | _result(sheet)


def _target(sheet, before):
    kept = [before["events"][idx] | dict(seq=seq, score_home=h, score_away=a, score_disagreement=None)
            for seq, (idx, (h, a)) in enumerate(_retained(sheet))]
    fields = _result(sheet) | dict(revision=sheet["revision"]+1)
    return dict(before=before, keep=sheet["keep"], fields=fields, events=kept)


def _images(conn, rows, lock, *, registered=None):
    """Complete before images from indexed fixture and season/fixture probes."""
    matches = {mid: dict(match=m, events=[]) for mid, m in conn.execute(
        "SELECT id,to_jsonb(m) FROM core.matches m WHERE id=ANY(%s::integer[]) ORDER BY id", (sorted(rows),))}
    by_season = defaultdict(list)
    for mid, row in rows.items():
        by_season[row[2]].append(mid)
    blocked = set()
    for sid, ids in sorted(by_season.items()):
        if registered is None:
            for check in (_OTHER, _EXTRA):
                blocked.update(m for m, in conn.execute(check, {"sid": sid, "mids": ids}))
        else:
            # _registered checks the same dependent tables, plus actions,
            # reports and the exact original match and club registrations.
            blocked.update(m for m in ids if not registered.get(m))
        for mid, event in conn.execute("""
                SELECT match_id,to_jsonb(e) FROM core.match_events e
                WHERE e.season_id=%s AND e.match_id=ANY(%s::integer[]) ORDER BY e.match_id,e.seq"""
                + (" FOR UPDATE" if lock else ""), (sid, ids)):
            matches[mid]["events"].append(event)
    return matches, blocked


def _plan(conn, headers, lock):
    scope = {k: s for k, s in _book().items() if (len(s["goals"]) == len(s["keep"])) == headers}
    kind = "archive_goal_scores" if headers else "archive_repeated_goals"
    return review(conn, lock, scope, kind, _PROOF, _events, _target)


def review(conn, lock, scope, kind, proof, events, target, *, linked=False):
    """Bind the full preimage, versioned club evidence and every proposed event."""
    ids = sorted(sheet["mid"] for sheet in scope.values())
    rows = {r[0]: list(r) for r in conn.execute(
        _BY_ID + (" FOR UPDATE OF m FOR SHARE OF cs" if lock else ""), (ids,))}
    context = {mid: rest for mid, *rest in conn.execute(_CONTEXT, (ids,))}
    teams = sorted({t for r in rows.values() for t in r[5:7] if t})
    links = conn.execute(sides._LINKS + (" FOR SHARE OF p,t" if lock else ""), (teams,)).fetchall()
    valid = {link[:5] for link in links if not link[-1]}
    registered, ownership = None, links
    if linked:
        from .archive_stage_proof import _registered
        references = {k: sheet["registered"] for k, sheet in scope.items()}
        registered, receipts = _registered(conn, list(rows.values()), references, lock)
        ownership = [links, receipts]
    images, blocked = _images(conn, rows, lock, registered=registered)
    blocked.update(mid for mid, in conn.execute("""
        SELECT entity_id FROM ops.identity_blocked_entities WHERE entity_type='match' AND entity_id=ANY(%s::integer[])
        UNION ALL SELECT id FROM ops.archive_removals WHERE kind='match' AND id=ANY(%s::integer[])""", (ids, ids)))
    changes, known, held = {}, set(), Counter()
    for key, sheet in scope.items():
        mid = sheet["mid"]
        if mid not in rows:
            held["absent"] += 1
            continue
        corrected = rows[mid] == _header(key, sheet, True)
        if (mid in blocked or _enriched(images[mid]["match"])
                or context.get(mid) != [sheet["country"], sheet["round"], sheet["position"], False]
                or rows[mid] != _header(key, sheet, corrected)):
            held["fixture"] += 1
        elif not _owners(sheet, valid) or (linked and any(
                ref and (ref, club[0], True, club[2], "opta") not in valid
                for ref, club in zip(sheet["independent_clubs"], sheet["clubs"], strict=True))):
            held["identity"] += 1
        elif not events(sheet, images[mid]["events"], corrected):
            held["goals"] += 1
        elif corrected:
            known.add(key)
        else:
            changes[key] = target(sheet, images[mid])
    plan = dict(kind=kind, evidence_sha256=proof,
                changes=changes, ownership_sha256=sides._digest(ownership), known=sorted(known), held=dict(held))
    report = dict(status="ok", matches=len(changes), known=len(known), absent=held.pop("absent", 0), held=dict(held),
                  copies=sum(max(0, len(v["before"]["events"])-len(v["events"])) for v in changes.values()),
                  seasons=sorted({v["before"]["match"]["season_id"] for v in changes.values()}),
                  plan_sha256=hashlib.sha256((archive_plans.canonical(plan)+"\n").encode()).hexdigest())
    return report, plan, {k: images[s["mid"]] for k, s in scope.items() if s["mid"] in images}


def _apply(conn, key, change):
    old = change["before"]
    sid, mid = old["match"]["season_id"], old["match"]["id"]
    copies = [i for i in range(len(old["events"])) if i not in change["keep"]]
    if copies:
        removed = conn.execute("""
            DELETE FROM core.match_events e
            WHERE e.season_id=%s AND e.match_id=%s AND e.event_type='goal' AND e.seq=ANY(%s::smallint[])
            RETURNING to_jsonb(e)""", (sid, mid, copies))
        if sorted((r[0] for r in removed), key=lambda r: r["seq"]) != [old["events"][i] for i in copies]:
            raise RuntimeError("archive copies changed under lock")
    # Compact in source order. The destination slot is either unchanged or
    # already available. No insert, rewrite of a scorer or player association.
    for i, event in zip(change["keep"], change["events"]):
        if event == old["events"][i]:
            continue
        result = conn.execute("""
            UPDATE core.match_events SET seq=%s,score_home=%s,score_away=%s,score_disagreement=NULL
            WHERE season_id=%s AND match_id=%s AND event_type='goal' AND seq=%s""",
            (event["seq"], event["score_home"], event["score_away"], sid, mid, i))
        if result.rowcount != 1:
            raise RuntimeError("archive sequence changed under lock")
    fields = change["fields"]
    result = conn.execute("""
        UPDATE core.matches SET home_score=%s,away_score=%s,home_score_90=%s,away_score_90=%s,
            home_penalty_score=%s,away_penalty_score=%s,revision=revision+1,updated_at=now()
        WHERE season_id=%s AND id=%s AND archive_key=%s AND revision=%s""",
        (fields["home_score"], fields["away_score"], fields.get("home_score_90"), fields.get("away_score_90"),
         fields.get("home_penalty_score"), fields.get("away_penalty_score"), sid, mid, key, old["match"]["revision"]))
    if result.rowcount != 1:
        raise RuntimeError("archive match changed under lock")
    return change["events"]


def repair(conn, *, dry_run=False, at_most=None, plan_sha256=None, headers=False):
    count = sum((len(s["goals"]) == len(s["keep"])) == headers for s in _book().values())
    return execute(conn, count, lambda lock: _plan(conn, headers, lock), _apply, dry_run, at_most, plan_sha256)


def execute(conn, count, plan_for, apply, dry_run, at_most, plan_sha256):
    """Share the read-only preview, locked revalidation, receipt and version bump."""
    if (dry_run and (at_most is not None or plan_sha256 is not None)) or (not dry_run and (
            type(at_most) is not int or not 1 <= at_most <= count
            or not isinstance(plan_sha256, str) or not re.fullmatch("[0-9a-f]{64}", plan_sha256))):
        return {"status": "invalid_scope"}
    try:
        with conn.transaction():
            if dry_run:
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            conn.execute("SET LOCAL lock_timeout='2s'")
            conn.execute("SET LOCAL TIME ZONE 'UTC'")
            if not dry_run and not conn.execute(f"""SELECT pg_try_advisory_xact_lock({_LOCK})
                      AND pg_try_advisory_xact_lock(hashtext('vega.archives.apply'))""").fetchone()[0]:
                return {"status": "locked"}
            report, plan, _ = plan_for(not dry_run)
            report.update(dry_run=dry_run, updated=0)
            if dry_run:
                return report
            if report["plan_sha256"] != plan_sha256 or report["matches"] > at_most:
                return report | {"status": "plan_changed"}
            if not plan["changes"]:
                return report
            # A stored or spent digest is never used for a second edit.
            checked, _, _ = plan_for(False)
            if checked["plan_sha256"] != plan_sha256:
                return report | {"status": "plan_changed"}
            if archive_plans.store_plan(conn, plan) != plan_sha256 or archive_plans._stored(conn, plan_sha256) != (plan, None):
                raise RuntimeError("archive plan not stored intact")
            expected_events = {k: apply(conn, k, v) for k, v in plan["changes"].items()}
            _, done, images = plan_for(False)
            if (set(done["known"]) != set(plan["known"]) | set(plan["changes"]) or done["changes"]
                    or done["held"] != plan["held"] or done["ownership_sha256"] != plan["ownership_sha256"]):
                raise RuntimeError("archive repair verification failed")
            after = {}
            for key, change in plan["changes"].items():
                image = images[key]
                expected = change["before"]["match"] | change["fields"] | {"updated_at": image["match"]["updated_at"]}
                if image != dict(match=expected, events=expected_events[key]):
                    raise RuntimeError("unreviewed change to archive facts")
                after[key] = image
            receipt = dict(kind=plan["kind"], after=after, after_sha256=sides._digest(after))
            saved = conn.execute("""UPDATE ops.archive_plans SET applied_at=now(),receipt=%s::jsonb
                                   WHERE sha256=%s AND applied_at IS NULL RETURNING receipt""",
                                 (archive_plans.canonical(receipt), plan_sha256)).fetchone()
            if saved != (receipt,):
                raise RuntimeError("archive receipt not stored intact")
            conn.execute("""
                INSERT INTO ops.resource_versions(resource_kind, resource_id)
                SELECT 'archive_season',sid FROM unnest(%s::int[]) AS t(sid) ORDER BY sid
                ON CONFLICT (resource_kind,resource_id) DO UPDATE SET
                    version=ops.resource_versions.version+1, updated_at=now()""", (report["seasons"],))
            return report | {"updated": report["matches"]}
    except psycopg.errors.LockNotAvailable:
        return {"status": "locked"}
