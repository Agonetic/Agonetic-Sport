"""Resumable archive audit. Only the opt-in process runs it. No shared historical jobs."""

from collections import Counter, defaultdict
from datetime import datetime, time, timedelta, timezone
import os
import signal
import threading
from zoneinfo import ZoneInfo

from psycopg import errors, sql

from . import scope
from .normalize import NormalizedFamily, NormalizationError, normalize_family, normalize_result
from .pitchapi import PitchClient, PitchError, DbPacer
from .seasons import SEASON, vega_edition, sporting_season, tournament_kind
from .store import Store, StoreError, FAMILY_TABLES, connect, digest
from .worker import Worker, DETAIL_ENDPOINTS, prefer_as_oom_victim

PARIS = ZoneInfo("Europe/Paris")
LOCK = "vega_v2_backfill_planner"
FAMILIES = list(DETAIL_ENDPOINTS)
DENIED = {"UNAUTHORIZED", "HTTP_ACCESS_DENIED", "PLAN_UPGRADE_REQUIRED", "SUBSCRIPTION_SUSPENDED"}
SUMMARY_FIELDS = (
    "home_team_id",
    "away_team_id",
    "home_score",
    "away_score",
    "status",
    "home_penalty_score",
    "away_penalty_score",
    "match_date",
    "kickoff_at",
)


def _busy(db, now):
    # Yield to the daily import without ever retaining its lock over HTTP.
    with db.transaction():
        if not db.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('vega_v2_panna_sync',0))").fetchone()[0]:
            return True
    return (
        db.execute(
            """
        SELECT 1 FROM ops.fetch_jobs WHERE state IN ('pending','leased') AND
          (lane='backfill' OR (lane IN ('score','details') AND run_after<=%s))
        LIMIT 1""",
            (now,),
        ).fetchone()
        is not None
    )


def _cycle(db, now):
    row = db.execute("""SELECT sunday,catalogued_at,retry_at,problem FROM ops.weekly_cycles
        WHERE finished_at IS NULL ORDER BY sunday LIMIT 1""").fetchone()
    if row:
        return row
    here = now.astimezone(PARIS)
    due = here.date() - timedelta(days=(here.weekday() + 1) % 7)
    if due == here.date() and here.time() < time(7, 15):
        due -= timedelta(days=7)
    # First activation waits for a Sunday. After downtime or a long cycle,
    # resume the most recent missed Sunday without replaying identical weeks.
    last = db.execute("SELECT max(sunday) FROM ops.weekly_cycles").fetchone()[0]
    if (last is None and here.date() != due) or (last is not None and last >= due):
        return None
    return db.execute(
        """INSERT INTO ops.weekly_cycles(sunday,started_at) VALUES(%s,%s)
        ON CONFLICT DO NOTHING RETURNING sunday,catalogued_at,retry_at,problem""",
        (due, now),
    ).fetchone()


def _outside_plan(label, first_season):
    # Access is defined by the provider's label, before mapping summer cups to our sporting season.
    found = SEASON.fullmatch(str(label))
    return first_season is not None and found is not None and int(found[1]) < first_season


def _catalogue(worker, sunday, now, closing, first_season):
    db = worker.conn
    response = worker.fetch("league", "/leagues", job={"global_key": "catalogue"})
    entries = scope.kept(response.data.get("leagues", []))
    if not entries:
        raise StoreError("EMPTY_CATALOGUE")
    known = set(db.execute("SELECT league,native_label FROM ops.weekly_editions WHERE sunday=%s", (sunday,)))
    seen = set()
    with db.transaction():
        for league in entries:
            key = league["id"]
            seasons = set(league.get("seasons") or [])
            if league.get("season"):
                seasons.add(league["season"])
            seasons = {label for label in seasons if not _outside_plan(label, first_season)}
            for label in seasons:
                seen.add((key, label))
            if not seasons or all((key, l) in known for l in seasons):
                continue
            problem = None
            new_league = not worker.store.has("competition", key)
            try:
                with db.transaction():
                    if any(not sporting_season(l, key, league.get("name")) for l in seasons):
                        raise StoreError("INVALID_SEASON")
                    permitted = dict(league, seasons=sorted(seasons))
                    if permitted.get("season") not in seasons:
                        permitted.pop("season", None)
                    worker.store.save_references(normalize_family("league", permitted), family="league")
            except (StoreError, NormalizationError, errors.UniqueViolation):
                problem = "CATALOGUE_IDENTITY"
            for label in sorted(seasons):
                db.execute(
                    """INSERT INTO ops.weekly_editions(sunday,league,native_label,country,problem,new_league)
                  VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                    (sunday, key, label, league.get("country_code"), problem, new_league),
                )
        if not seen:
            raise StoreError("EMPTY_CATALOGUE")
        for key, label in known - seen:
            db.execute(
                """UPDATE ops.weekly_editions SET problem=coalesce(problem,'CATALOGUE_REMOVAL')
                WHERE sunday=%s AND league=%s AND native_label=%s""",
                (sunday, key, label),
            )
        done = closing and not (seen - known)
        db.execute(
            """UPDATE ops.weekly_cycles SET catalogued_at=%s, finished_at=%s, problem=NULL,
           retry_at=NULL,attempts=0 WHERE sunday=%s""",
            (now, now if done else None, sunday),
        )
    return done


def _same_score(old, incoming):
    return all(a is None or b is None or a == b for a, b in zip(old, incoming))


def _identify(db, store, eid, sid, rows, label, competition, name):
    """Check all recording sources, including archive and retired keys, before creating."""
    # A postponed tournament may retain its original label. Use the same
    # sporting year as the catalogue. A civil-year league stays in that year.
    last_year = int(label[-4:])
    if tournament_kind(competition, name):
        season = sporting_season(label, competition, name)
        if season and int(season[:4]) == sid:
            last_year = max(last_year, int(season[-4:]))
    candidates = defaultdict(list)
    by_id = {}
    for mid, home, away, day, at, status, h, a, ph, pa, active in db.execute(
        """
        SELECT m.id,coalesce(h.merged_into,h.id),coalesce(a.merged_into,a.id),m.match_date,m.kickoff_at,
               m.status::text,m.home_score,m.away_score,m.home_penalty_score,m.away_penalty_score,
               p.provider_key FROM core.matches m
        LEFT JOIN core.teams h ON h.id=m.home_team_id LEFT JOIN core.teams a ON a.id=m.away_team_id
        LEFT JOIN core.provider_ids p ON p.entity_type='match' AND p.provider='pitchapi' AND p.is_current AND p.entity_id=m.id
        WHERE m.season_id=%s AND m.competition_season_id=%s""",
        (sid, eid),
    ):
        by_id[mid] = (home, away, day, at, status, (h, a, ph, pa), active)
        candidates[home, away].append(mid)
    keys = [r["id"] for r in rows]
    bindings = {
        k: (m, active)
        for k, m, active in db.execute(
            """SELECT provider_key,entity_id,is_current
        FROM core.provider_ids WHERE provider='pitchapi' AND entity_type='match' AND provider_key=ANY(%s)""",
            (keys,),
        )
    }

    def pair(r):
        return tuple(store.resolve("team", r[k]) for k in ("home_team_id", "away_team_id"))

    def identity(r):
        return tuple(sorted(pair(r))), r.get("match_date")

    natural = Counter(map(identity, rows))
    repeated = Counter(keys)
    for r in rows:
        key, day, status = r["id"], r.get("match_date"), r.get("status")
        home, away = pair(r)
        score = tuple(r.get(c) for c in ("home_score", "away_score", "home_penalty_score", "away_penalty_score"))

        def choose():
            if not day or not status or home == away or (status == "finished" and None in score[:2]):
                return "MISSING_IDENTITY", None
            if not int(label[:4]) <= day.year <= last_year:
                return "OUTSIDE_EDITION", None
            if repeated[key] > 1 or natural[identity(r)] > 1:
                return "DUPLICATE", None
            if key in bindings:
                mid, active = bindings[key]
                if not active or mid not in by_id:
                    return "RETIRED_OR_MOVED", None
                h, a, old, at, state, points, _ = by_id[mid]
                if (h, a) != (home, away) or (
                    state == "finished"
                    and (status != "finished" or not _same_score(points, score) or not old or abs((old - day).days) > 1)
                ):
                    return "IDENTITY_CONFLICT", None
                changes = (old, at, state) != (day, r.get("kickoff_at"), status) or any(
                    a != b and b is not None for a, b in zip(points, score)
                )
                return ("corrected" if changes else "active"), mid
            # A fixture elsewhere, a reversal or an ambiguous postponed game
            # requires review. A cup and a league can feature the same clubs.
            possible = candidates[home, away]
            exact = [m for m in possible if by_id[m][2] == day]
            near = db.execute(
                """SELECT m.id FROM core.matches m JOIN core.teams h ON h.id=m.home_team_id
                JOIN core.teams a ON a.id=m.away_team_id
                WHERE m.match_date BETWEEN %(day)s::date-1 AND %(day)s::date+1
                  AND coalesce(h.merged_into,h.id)=ANY(%(clubs)s)
                  AND coalesce(a.merged_into,a.id)=ANY(%(clubs)s) LIMIT 2""",
                {"day": day, "clubs": [home, away]},
            ).fetchall()
            if len(exact) == 1 and near == [(exact[0],)]:
                mid = exact[0]
                *_, state, points, active = by_id[mid]
                if (
                    active
                    or not _same_score(points, score)
                    or (state == "finished" and (status != "finished" or None in points[:2]))
                ):
                    return "SCORE_OR_KEY_CONFLICT", None
                return "linked", mid
            if near or possible or any(v[2] == day and {home, away}.intersection(v[:2]) for v in by_id.values()):
                return "AMBIGUOUS", None
            return "created", None

        yield r, *choose()


def _edition(worker, ticket, country, now):
    db, store = worker.conn, worker.store
    sunday, league, label = ticket
    result = worker.fetch("league_matches", "/leagues/" + league + "/matches", {"season": label, "status": "all"})
    header = result.data.get("league", {})
    matches = result.data.get("matches")
    labels = [block["season"] for block in (header, result.data) if "season" in block]
    if (
        header.get("id") != league
        or header.get("country_code", country) != country
        or not isinstance(matches, list)
        or any(t != label for t in labels)
        or any(row.get("season", label) != label for row in matches)
        or (not labels and (not matches or not all(row.get("season") == label for row in matches)))
    ):
        raise StoreError("CALENDAR_IDENTITY_MISMATCH")
    batch = normalize_result("league_matches", result)
    groups = defaultdict(list)
    groups[vega_edition(league, label)]
    for row in batch.rows.get("core.matches", []):
        expected = vega_edition(league, label, row.get("match_date"))
        if (
            row.get("provider_competition_id", expected[0]) != expected[0]
            or row.get("provider_season", expected[1]) != expected[1]
        ):
            raise StoreError("CALENDAR_IDENTITY_MISMATCH")
        groups[expected].append(row)
    counts = Counter()
    withdrawn = set()
    keys = set()
    with db.transaction(), store._tx_cache():
        store.references(
            NormalizedFamily(
                references=[
                    r for r in batch.references if r.entity_type == "team" and not store.has("team", r.provider_key)
                ]
            )
        )
        for (competition, native), rows in groups.items():
            cid = store.resolve("competition", competition)
            edition = db.execute(
                "SELECT id,season_id FROM core.competition_seasons WHERE competition_id=%s AND native_label=%s",
                (cid, native),
            ).fetchone()
            eid, sid = edition or store.edition(cid, native)
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"fixture_ed:{eid}",))
            previous = {
                k
                for (k,) in db.execute(
                    """SELECT p.provider_key FROM core.matches m JOIN core.provider_ids p
                       ON p.entity_id=m.id AND p.entity_type='match' AND p.provider='pitchapi' AND p.is_current
                       WHERE m.season_id=%s AND m.competition_season_id=%s""",
                    (sid, eid),
                )
            }
            withdrawn.update(previous - {r["id"] for r in rows})
            counts["removed"] = len(withdrawn)
            name = db.execute("SELECT name FROM core.competitions WHERE id=%s", (cid,)).fetchone()[0]
            chosen = list(_identify(db, store, eid, sid, rows, native, competition, name))
            for r, action, mid in chosen:
                key = r["id"]
                if key in keys:
                    counts["duplicates"] += 1
                    continue
                keys.add(key)
                problem = action if action.isupper() else None
                if problem is None and action != "active":
                    try:
                        with db.transaction():
                            clean = {
                                k: v for k, v in r.items() if v is not None and k not in ("referee_id", "venue_id")
                            }
                            payload = NormalizedFamily(
                                rows={"core.matches": [clean]}, collector_received_at=batch.collector_received_at
                            )
                            (made,) = store.save_matches(payload, eid, family="league_matches")
                            if (
                                not made
                                or (mid and made != mid)
                                or not db.execute(
                                    """SELECT 1 FROM core.provider_ids
                              WHERE entity_type='match' AND provider='pitchapi' AND provider_key=%s
                                AND is_current AND entity_id=%s""",
                                    (key, made),
                                ).fetchone()
                            ):
                                raise StoreError("IDENTITY_CHANGED")
                            mid = made
                    except (StoreError, errors.UniqueViolation):
                        problem = "IDENTITY_REVIEW"
                counts["held" if problem else action] += 1
                if problem == "DUPLICATE":
                    counts["duplicates"] += 1
                due = FAMILIES if not problem and r["status"] == "finished" else []
                priority = 0 if action != "active" else 1
                if due and priority:
                    coverage = db.execute(
                        """SELECT count(*) FROM ops.family_state WHERE match_id=%s AND status='ok'""", (mid,)
                    ).fetchone()[0]
                    if coverage >= len(FAMILIES):
                        priority = 2
                db.execute(
                    """INSERT INTO ops.weekly_fixtures
                   (sunday,league,native_label,match_key,match_id,season_id,priority,remaining,expected,problem)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (*ticket, key, None if problem else mid, sid, priority, due, len(due), problem),
                )
        db.execute(
            """UPDATE ops.weekly_editions SET checked_at=%s,listed=%s,linked=%s,created=%s,corrected=%s,
           held=%s,removed=%s,duplicates=%s,withdrawn=%s WHERE sunday=%s AND league=%s AND native_label=%s""",
            (
                now,
                len(keys),
                *(counts[k] for k in ("linked", "created", "corrected", "held", "removed", "duplicates")),
                sorted(withdrawn),
                *ticket,
            ),
        )


def _record(db, mid, key, family, now, batch, outcome):
    fingerprint = digest(batch) if outcome == "ok" else None
    db.execute(
        """INSERT INTO ops.match_observations AS o
      (match_id,provider,family,provider_key,checked_at,fingerprint,outcome,good_at)
      VALUES(%s,'pitchapi',%s,%s,%s,%s,%s,%s)
      ON CONFLICT(match_id,provider,family) DO UPDATE SET
         provider_key=excluded.provider_key,checked_at=excluded.checked_at,outcome=excluded.outcome,
         fingerprint=coalesce(excluded.fingerprint,o.fingerprint),good_at=coalesce(excluded.good_at,o.good_at)""",
        (mid, family, key, now, fingerprint, outcome, now if fingerprint else None),
    )


def _detail(worker, ticket, fixture, now):
    from . import stat_observations, joined_details

    db, store = worker.conn, worker.store
    key, mid, sid, family = fixture
    if worker._provider_key("match", mid) != key:
        raise StoreError("INACTIVE_KEY")
    suffix, parser = DETAIL_ENDPOINTS[family]
    result = worker.fetch(family, "/matches/" + key + suffix, job={"entity_type": "match", "entity_id": mid})
    data = normalize_result(parser, result, match_id=key)
    outcome = "unavailable" if data.coverage == "unavailable" else "ok" if any(data.rows.values()) else "empty"
    with db.transaction(), store._tx_cache():
        if family == "summary":
            ed = db.execute("SELECT competition_season_id FROM core.matches WHERE id=%s", (mid,)).fetchone()
            if not ed:
                raise StoreError("MOVED")
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"fixture_ed:{ed[0]}",))
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", ("pitchapi:match:" + key,))
        record = db.execute(
            """SELECT m.competition_season_id,m.home_team_id,m.away_team_id,m.source::text,
            m.home_score,m.away_score,m.home_penalty_score,m.away_penalty_score,m.match_date
            FROM core.matches m JOIN core.provider_ids p ON p.entity_type='match' AND p.provider='pitchapi'
             AND p.entity_id=m.id AND p.is_current AND p.provider_key=%s
            WHERE m.id=%s AND m.season_id=%s AND m.status='finished' FOR UPDATE OF m""",
            (key, mid, sid),
        ).fetchone()
        if not record:
            raise StoreError("INACTIVE_KEY")
        eid, h, a, source, *scores = record
        owned = store._family_owned_by_opta(mid, family) or (family == "summary" and source != "pitchapi")
        changed = False
        conflicts = 0
        if not owned and family != "summary":
            previous = dict(
                db.execute(
                    "SELECT family::text,status::text FROM ops.family_state WHERE match_id=%s AND family=%s",
                    (mid, family),
                )
            )
            # Never erase a reliable list, even if a partial feed isn't empty.
            if outcome == "ok" and family not in stat_observations.TYPES and previous.get(family) == "ok":
                for table in FAMILY_TABLES[family]:
                    received = len(data.rows.get("core." + table, ()))
                    if db.execute(
                        sql.SQL("SELECT 1 FROM core.{} WHERE season_id=%s AND match_id=%s OFFSET %s LIMIT 1").format(
                            sql.Identifier(table)
                        ),
                        (sid, mid, received),
                    ).fetchone():
                        raise StoreError("PARTIAL_LIST")
            if outcome in ("empty", "unavailable") and previous.get(family) not in ("ok", "unavailable"):
                # Store records the exact reason in missing_match_data. An
                # empty list has been checked and is no longer pending.
                # A previous real row wins over a later negative response.
                if not any(
                    db.execute(
                        sql.SQL("SELECT 1 FROM core.{} WHERE season_id=%s AND match_id=%s LIMIT 1").format(
                            sql.Identifier(t)
                        ),
                        (sid, mid),
                    ).fetchone()
                    for t in FAMILY_TABLES[family]
                ):
                    store.save_family(mid, family, data, provider_key=key)
        if outcome == "ok":
            if family in ("events", "shots"):
                items = data.rows["core." + FAMILY_TABLES[family][0]]
                field = "event_type" if family == "events" else "outcome"
                goals = [i for i in items if i.get(field) == "goal" and i.get("period") != "penalties"]
                if len(goals) != sum(scores[:2]):
                    raise StoreError("TOTAL_CONFLICT")
                if not any(i.get("is_own_goal") for i in goals):
                    tally = Counter(store.resolve("team", i.get("team_id")) for i in goals)
                    if (tally[h], tally[a]) != tuple(scores[:2]):
                        raise StoreError("TOTAL_CONFLICT")
            if family == "summary":
                (row,) = data.rows["core.matches"]
                competition, label = vega_edition(ticket[1], ticket[2], row.get("match_date"))
                if (
                    row.get("provider_season", label) != label
                    or row.get("provider_competition_id", competition) != competition
                ):
                    raise StoreError("SUMMARY_CONFLICT")
                if (
                    row.get("home_score") is None
                    or row.get("away_score") is None
                    or row["id"] != key
                    or tuple(store.resolve("team", row[f]) for f in SUMMARY_FIELDS[:2]) != (h, a)
                    or not _same_score(
                        scores,
                        [
                            row.get(k)
                            for k in (
                                "home_score",
                                "away_score",
                                "home_penalty_score",
                                "away_penalty_score",
                                "match_date",
                            )
                        ],
                    )
                    or row.get("status") != "finished"
                ):
                    raise StoreError("SUMMARY_CONFLICT")
                if not owned:
                    before = db.execute("SELECT revision FROM core.matches WHERE id=%s", (mid,)).fetchone()
                    from dataclasses import replace

                    clean = replace(data, rows={"core.matches": [{k: v for k, v in row.items() if v is not None}]})
                    if store.save_matches(clean, eid, family="summary") != [mid]:
                        raise StoreError("MOVED")
                    changed = before != db.execute("SELECT revision FROM core.matches WHERE id=%s", (mid,)).fetchone()
            elif owned:
                if family in stat_observations.TYPES:
                    changed, conflicts = stat_observations.observe(store, mid, sid, family, data, now, True, (h, a))
                elif family in ("shots", "events", "lineups"):
                    changed, conflicts = joined_details.fill_verified(store, mid, sid, family, data, (h, a))
                if changed:
                    store._dirty(mid, eid, store._scopes(mid, FAMILY_TABLES[family], season_id=sid), edition_wide=False)
                    db.execute("UPDATE core.matches SET revision=revision+1,updated_at=now() WHERE id=%s", (mid,))
                    store._flush_dirty_scopes()
                    store._flush_versions()
            else:
                candidate = (
                    stat_observations.complete_stats(store, mid, sid, family, data, (h, a))
                    if family in stat_observations.TYPES
                    else data
                )
                changed = store.save_family(mid, family, candidate, provider_key=key)
                if family in stat_observations.TYPES:
                    _, conflicts = stat_observations.observe(store, mid, sid, family, data, now, False, (h, a))
        _record(db, mid, key, family, now, data, outcome)
        db.execute(
            """UPDATE ops.weekly_fixtures SET remaining=remaining[2:],checked=checked+1,
            unavailable=unavailable+%s,empty_answers=empty_answers+%s,written=written+%s,
            protected=protected+%s,retained=retained+%s,conflicts=conflicts+%s
            WHERE sunday=%s AND league=%s AND native_label=%s AND match_key=%s""",
            (
                int(outcome == "unavailable"),
                int(outcome == "empty"),
                int(bool(changed)),
                int(owned),
                int(owned and outcome == "ok" and not changed),
                conflicts,
                *ticket,
                key,
            ),
        )


def _error_code(error):
    if isinstance(error, (StoreError, NormalizationError)):
        return str(error)
    code = getattr(error, "code", None) or type(error).__name__
    if isinstance(error, PitchError) and error.status in (401, 403) and code not in DENIED:
        return "HTTP_ACCESS_DENIED"
    return code


def _step(worker, sunday, now, catalogued, first_season):
    db = worker.conn
    if not catalogued:
        return _catalogue(worker, sunday, now, False, first_season)
    edition = db.execute(
        """SELECT league,native_label,country FROM ops.weekly_editions WHERE sunday=%s
        AND problem IS NULL AND checked_at IS NULL ORDER BY native_label DESC,league LIMIT 1""",
        (sunday,),
    ).fetchone()
    fixture = None
    if not edition:
        fixture = db.execute(
            """SELECT league,native_label,match_key,match_id,season_id,remaining[1]
            FROM ops.weekly_fixtures WHERE sunday=%s AND cardinality(remaining)>0
            ORDER BY priority,league,native_label,match_key LIMIT 1""",
            (sunday,),
        ).fetchone()
    if not edition and not fixture:
        return _catalogue(worker, sunday, now, True, first_season)
    ticket = (sunday, *(edition or fixture)[:2])
    try:
        # A cycle might have started with a different access window. Recheck before any request.
        if _outside_plan(ticket[2], first_season):
            raise StoreError("OUTSIDE_PLAN")
        if edition:
            _edition(worker, ticket, edition[2], now)
        else:
            _detail(worker, ticket, fixture[2:], now)
    except (PitchError, StoreError, NormalizationError) as error:
        code = _error_code(error)
        if isinstance(error, PitchError) and code not in DENIED | {"RESOURCE_NOT_FOUND", "INVALID_PARAMETER"}:
            raise
        if edition:
            db.execute(
                """UPDATE ops.weekly_editions SET problem=%s
                WHERE sunday=%s AND league=%s AND native_label=%s""",
                (code, *ticket),
            )
        else:
            # Keep refusals and identity failures open. A single missing
            # endpoint should not block unrelated families of the same match.
            discard = code in {"OUTSIDE_PLAN", "INACTIVE_KEY", "MOVED", "UNRESOLVED_REFERENCE", "IDENTITY_CHANGED"}
            db.execute(
                """UPDATE ops.weekly_fixtures SET problem=coalesce(problem,%s),
                remaining=CASE WHEN %s THEN remaining WHEN %s THEN '{}'::text[] ELSE remaining[2:] END
                WHERE sunday=%s AND league=%s AND native_label=%s AND match_key=%s""",
                (code, code in DENIED, discard, *ticket, fixture[2]),
            )
        if code in DENIED:
            db.execute("UPDATE ops.weekly_cycles SET problem=%s WHERE sunday=%s", (code, sunday))
            return True
    return False


def withdraw_editions(db, sunday=None, league_keys=()):
    """Discard both cursors, including fixtures with no local match yet."""
    with db.transaction():
        keys = set(league_keys) | set(scope.REMOVED)
        keys.update(key for key, country in db.execute(
            """SELECT DISTINCT league,country FROM ops.weekly_editions
               WHERE (%s::date IS NULL OR sunday=%s)""", (sunday, sunday)) if scope.excluded(country))
        for table in ("weekly_fixtures", "weekly_editions"):
            db.execute(f"""DELETE FROM ops.{table} WHERE league=ANY(%s)
                           AND (%s::date IS NULL OR sunday=%s)""", (sorted(keys), sunday, sunday))


def advance(worker, *, limit=1, first_season=None):
    """At most limit calls. Hold the same session lock as the historical planner;
    never keep a database transaction open over HTTP."""
    db = worker.conn
    if not db.execute("SELECT pg_try_advisory_lock(hashtextextended(%s,0))", (LOCK,)).fetchone()[0]:
        return 0
    calls = 0
    resumed = set()
    try:
        for _ in range(limit):
            now = worker.clock()
            cycle = _cycle(db, now)
            if not cycle or _busy(db, now):
                break
            sunday, catalogued, retry, problem = cycle
            if (retry and now < retry) or problem in DENIED:
                break
            calls += 1
            try:
                if catalogued and sunday not in resumed:
                    withdraw_editions(db, sunday)
                    resumed.add(sunday)
                done = _step(worker, sunday, now, catalogued, first_season)
            except (
                PitchError,
                StoreError,
                NormalizationError,
                errors.LockNotAvailable,
                errors.DeadlockDetected,
            ) as error:
                code = _error_code(error)
                deadline = max(
                    now + timedelta(seconds=getattr(error, "retry_after", None) or 60),
                    getattr(error, "retry_after_at", None) or now,
                )
                db.execute(
                    """UPDATE ops.weekly_cycles SET problem=%s,retry_at=%s,
                    attempts=attempts+1 WHERE sunday=%s""",
                    (code, deadline, sunday),
                )
                break
            if done:
                break
            if retry:
                db.execute("UPDATE ops.weekly_cycles SET problem=NULL,retry_at=NULL WHERE sunday=%s", (sunday,))
    finally:
        db.execute("SELECT pg_advisory_unlock(hashtextextended(%s,0))", (LOCK,))
    return calls


def report(db, now, sunday=None):
    """One bounded summary per edition. Coverage of the site excludes head-to-head."""
    row = db.execute(
        """SELECT sunday,started_at,finished_at,problem,retry_at FROM ops.weekly_cycles
        WHERE (%s::date IS NULL OR sunday=%s) ORDER BY sunday DESC LIMIT 1""",
        (sunday, sunday),
    ).fetchone()
    if not row:
        return None
    day, start, finish, problem, retry = row
    due = datetime.combine(day + timedelta(days=7), time(7, 15), tzinfo=PARIS)
    editions = []
    for (
        league,
        label,
        checked,
        issue,
        listed,
        linked,
        created,
        corrected,
        held,
        removed,
        duplicates,
        new_league,
        withdrawn,
    ) in db.execute(
        """
        SELECT league,native_label,checked_at,problem,listed,linked,created,corrected,held,removed,duplicates,new_league,withdrawn
        FROM ops.weekly_editions WHERE sunday=%s ORDER BY league,native_label""",
        (day,),
    ):
        cur = db.execute(
            """SELECT count(*) FILTER(WHERE f.problem IS NOT NULL) AS errors,
            count(*) FILTER(WHERE f.match_id IS NOT NULL AND f.problem IS DISTINCT FROM 'INACTIVE_KEY'
              AND f.problem IS DISTINCT FROM 'MOVED') AS resolved,
            coalesce(sum(f.expected),0)::int AS expected, coalesce(sum(f.checked),0)::int AS checked,
            coalesce(sum(f.unavailable),0)::int AS unavailable,coalesce(sum(f.empty_answers),0)::int AS empty,
            coalesce(sum(f.written),0)::int AS written,coalesce(sum(f.protected),0)::int AS protected,
            coalesce(sum(f.conflicts),0)::int AS conflicts,coalesce(sum(f.retained),0)::int AS retained,
            count(*) FILTER(WHERE f.expected>0 AND f.checked=f.expected AND NOT g.partial AND c.shots='ok' AND c.events='ok' AND c.team_stats='ok'
              AND c.lineups='ok' AND c.player_stats='ok' AND c.advanced='ok' AND c.advanced_players='ok'
              AND c.heatmaps='ok' AND c.network='ok' AND c.momentum='ok' AND c.player_halves='ok'
              AND f.empty_answers=0 AND f.problem IS NULL) AS complete
            FROM ops.weekly_fixtures f LEFT JOIN core.match_coverage c
              ON c.match_id=f.match_id AND c.season_id=f.season_id
            LEFT JOIN LATERAL (SELECT partial FROM ops.match_publication_gaps
               WHERE season_id=f.season_id AND match_id=f.match_id LIMIT 1) g ON true
            WHERE f.sunday=%s AND f.league=%s AND f.native_label=%s""",
            (day, league, label),
        )
        totals = dict(zip((c.name for c in cur.description), cur.fetchone()))
        totals["unresolved"] = listed - totals["resolved"]
        totals["remaining"] = totals["expected"] - totals["checked"]
        totals["received"] = totals["checked"] - totals["empty"] - totals["unavailable"]
        totals["unchanged"] = totals["received"] - totals["written"] - totals["retained"]
        editions.append(
            dict(
                league=league,
                label=label,
                last_calendar=checked,
                problem=issue,
                listed=listed,
                linked=linked,
                created=created,
                corrected=corrected,
                held=held,
                removed=removed,
                duplicates=duplicates,
                new_league=new_league,
                withdrawn=withdrawn,
                **totals,
            )
        )
    return dict(
        sunday=day,
        started=start,
        finished=finish,
        problem=problem,
        retry_at=retry,
        late=(finish or now) > due,
        calendars_read=sum(e["last_calendar"] is not None for e in editions),
        calendars_expected=len(editions),
        verified=bool(
            finish
            and editions
            and not problem
            and not any(
                e["problem"]
                or e["unresolved"]
                or e["remaining"]
                or e["removed"]
                or e["errors"]
                or e["conflicts"]
                or e["duplicates"]
                or not e["last_calendar"]
                for e in editions
            )
        ),
        editions=editions,
    )


def main():
    """Supervised by the collector, with a connection and quota pacing of its own."""
    import argparse
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", action="store_true", help="Last cycle and each of its editions, read only")
    parser.add_argument("--first-season", type=int, default=2021, help="Earliest provider season covered by the subscription")
    parser.add_argument("--limit", type=int, help="Bound the trial to this many calls")
    args = parser.parse_args()
    stopping = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stopping.set())
    with connect(os.environ["V2_DATABASE_URL"]) as db:
        if args.report:
            print(json.dumps(report(db, datetime.now(timezone.utc)), default=str))
            return
        client = PitchClient(os.environ["PITCHAPI_API_KEY"], interval=0.5, retries=0, pacer=DbPacer(db), stop=stopping.is_set)
        worker = Worker(Store(db), client, lanes=("backfill",))
        if args.limit is not None:
            advance(worker, limit=args.limit, first_season=args.first_season)
            print(json.dumps(report(db, worker.clock()), default=str))
            return
        prefer_as_oom_victim()
        try:
            os.nice(10)
        except (AttributeError, OSError):
            pass
        try:
            previous = None
            while not stopping.is_set():
                worked = advance(worker, first_season=args.first_season)
                if previous is None or not worked:
                    state = db.execute("""SELECT sunday,finished_at IS NOT NULL,problem,retry_at
                        FROM ops.weekly_cycles ORDER BY sunday DESC LIMIT 1""").fetchone()
                    if previous != (state,):
                        print(json.dumps(dict(event="weekly_collection", first_season=args.first_season,
                                              schedule="Sunday 07:15 Europe/Paris", cycle=state), default=str), flush=True)
                        previous = (state,)
                if not worked:
                    stopping.wait(15)
        finally:
            client.close()


if __name__ == "__main__":
    main()
