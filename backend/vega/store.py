"""Transactional typed persistence into the PostgreSQL database."""

import contextlib
from datetime import date, datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import re
from urllib.parse import parse_qs, urlparse

import psycopg
from psycopg import sql

from . import joined_details, ml_observations
from .league_meetings import ReviewedMeetings
from .normalize import NormalizedFamily, number
from .period_scores import SCORE_FIELDS, SCORE_PHASES, consistent
from .seasons import LAST_ARCHIVE_SEASON, season_id, sporting_season

FAMILY_TABLES = {
    "shots": ("shots",),
    "events": ("match_events",),
    "lineups": ("lineups", "lineup_players"),
    "momentum": ("match_momentum",),
    "team_stats": ("team_match_stats",),
    "player_stats": ("player_match_stats",),
    "player_halves": ("player_match_half_stats",),
    "advanced": ("team_match_advanced",),
    "advanced_players": ("player_match_advanced",),
    "network": ("pass_network_teams", "pass_network_nodes", "pass_network_edges"),
    "heatmaps": ("team_heatmaps", "player_heatmaps"),
    "h2h": ("match_h2h", "match_h2h_meetings"),
}
# What the calculator reads of each family (calculator.PLAYER_SQL, TEAM_SQL and the game states, preview_insights,
# agg.refresh_match_zeros, agg.refresh_player_list): a family queues the rows it can change and no other. Momentum, passing
# networks, halves and head-to-heads feed no edition aggregate. The versions of the match, its clubs and players still move.
_NONE, _CLUBS, _BOTH = frozenset(), frozenset({"team_season"}), frozenset({"team_season", "player_season"})
CALCULATED = {
    "shots": _CLUBS, "events": _CLUBS, "team_stats": _CLUBS, "advanced": _CLUBS, "heatmaps": _CLUBS,
    "lineups": _BOTH, "player_stats": _BOTH, "advanced_players": _BOTH,
    "momentum": frozenset(), "network": frozenset(), "player_halves": frozenset(), "h2h": frozenset(),
}
# The statuses whose matches the aggregates count (calculator.py, models.py): nothing of another match moves a figure.
COUNTED_STATUSES = ("finished", "awarded")
# The tables that say who played a match: at the final whistle these players' seasons count it.
PLAYED = ("player_match_stats", "player_match_advanced", "lineup_players")
# Cells of core.matches that no edition aggregate reads: often filled hours after the final whistle.
UNCALCULATED_CELLS = frozenset({"attendance", "venue_id", "referee_id"})
# A competition's country where PitchAPI gives the wrong one, by its key, reviewed one by one:
# it writes "INT" for the Turkish second division (TFF 1. Lig, all clubs Turkish), which made
# its matches read as international ones.
COMPETITION_COUNTRIES = {"l_1BFfna": "TUR"}
# The cells of core.matches each score phase of core.match_score_selections governs (186; backend/panna/FAILURE_MODES.md
# section 8): a selected pair is written by its arbitration only, whatever this writer's row holds.
GOVERNED_CELLS = {"half_time": ("home_score_ht", "away_score_ht")}
# Cells of core.matches governed by Opta once Opta owns a match's summary (GH278 native, PN-06):
# PitchAPI never overwrites Opta's non-NULL values (nor resets source) and may only fill NULL cells,
# EXCEPT for validated forward fixture lifecycle transitions, unplayed reschedules, and post-ET
# score phases preserving Opta's 90-min score in home_score_90/away_score_90 (PN-81 / OP-04).
OPTA_MATCH_CELLS = (
    "status", "match_date", "kickoff_at", "home_team_id", "away_team_id",
    "home_score", "away_score", "home_score_ht", "away_score_ht",
    "home_score_90", "away_score_90",
    "home_score_et", "away_score_et", "home_penalty_score", "away_penalty_score",
    "venue_id", "referee_id", "attendance", "source",
)
_LIFECYCLE_FORWARD = frozenset({
    ("not_started", "postponed"),
    ("not_started", "suspended"),
    ("not_started", "in_play"),
    ("not_started", "finished"),
    ("not_started", "awarded"),
    ("not_started", "canceled"),
    ("in_play", "suspended"),
    ("in_play", "finished"),
    ("in_play", "awarded"),
    ("in_play", "canceled"),
    ("postponed", "not_started"),
    ("postponed", "suspended"),
    ("postponed", "in_play"),
    ("postponed", "finished"),
    ("postponed", "awarded"),
    ("postponed", "canceled"),
    ("suspended", "not_started"),
    ("suspended", "postponed"),
    ("suspended", "in_play"),
    ("suspended", "finished"),
    ("suspended", "awarded"),
    ("suspended", "canceled"),
})

ENTITY_TABLE = {
    "competition": "competitions",
    "team": "teams",
    "player": "players",
    "coach": "coaches",
    "referee": "referees",
    "venue": "venues",
    "match": "matches",
}
# The picture that a reference gives with its image_url: kind of asset, column of the entity.
ENTITY_ASSET = {
    "competition": ("logo", "logo_asset_id"),
    "team": ("crest", "crest_asset_id"),
    "player": ("photo", "photo_asset_id"),
}
FOREIGN_KIND = {
    "team_id": "team",
    "home_team_id": "team",
    "away_team_id": "team",
    "player_id": "player",
    "related_player_id": "player",
    "keeper_id": "player",
    "from_player_id": "player",
    "to_player_id": "player",
    "coach_id": "coach",
    "referee_id": "referee",
    "venue_id": "venue",
}


def _periods_conflict(row, existing):
    """Compare complete reports before filling any gaps in an owned result."""
    proposed = []
    for field, prior in zip(SCORE_FIELDS, existing, strict=True):
        reported = row.get(field)
        if reported is not None and prior is not None and reported != prior:
            return True
        proposed.append(prior if reported is None else reported)
    return not consistent(proposed)


def _keep_pitch_periods(row, existing):
    """Pitch can correct a stated pair. A partial feed cannot withdraw other phases."""
    for field, old in zip(SCORE_FIELDS, existing, strict=True):
        if old is not None and row.get(field) is None:
            row.pop(field, None)
    new = tuple(row.get(field, prior) for field, prior in zip(SCORE_FIELDS, existing, strict=True))
    changed = new[:2] != existing[:2]
    lost_decider = changed and any(old is not None and field not in row
                                    for field, old in zip(SCORE_FIELDS[4:], existing[4:], strict=True))
    if lost_decider or not consistent(new):
        for field in SCORE_FIELDS:
            row.pop(field, None)


def cancellation_day(row):
    """If the two dates disagree, neither can withdraw a result played after the earlier date."""
    if row.get("status") != "canceled":
        return None
    day, kickoff = row.get("match_date"), row.get("kickoff_at")
    if isinstance(day, datetime):
        day = day.date()
    elif isinstance(day, str):
        day = date.fromisoformat(day[:10])
    if isinstance(kickoff, datetime):
        utc = kickoff.astimezone(timezone.utc).date()
        return min(day, utc) if day else utc
    return day


def obsolete_cancellation(status, day, stored_status, stored_day):
    """Cancel the old date without withdrawing the result of a later replay."""
    return (status == "canceled" and stored_status in COUNTED_STATUSES
            and day is not None and stored_day is not None and day < stored_day)


def _pitch_restart(row, current, day):
    """Pitch can withdraw its own early whistle, never a decided tie or an award."""
    if current[6] != "finished" or day is None or current[5] is None or any(v is not None for v in current[12:]):
        return False
    if row.get("status") == "not_started":
        return day > current[5] and all(row.get(field) is None for field in SCORE_FIELDS)
    if row.get("status") != "in_play" or day != current[5]:
        return False
    return all(row.get(field) is not None and (value is None or row[field] >= value)
               for field, value in zip(SCORE_FIELDS[:2], current[8:10], strict=True))


def _terminal_periods(row, previous=()):
    """Keep the first final result independent of a running shoot-out or an impossible split."""
    awarded = row.get("status") == "awarded"
    total = row.get("home_score"), row.get("away_score")
    if awarded or None in total:
        for field in SCORE_FIELDS[2:]:
            row.pop(field, None)
    else:
        # A bad half or a tied running tally cannot discredit the other periods.
        if row.get("home_penalty_score") == row.get("away_penalty_score"):
            for field in SCORE_FIELDS[8:]:
                row.pop(field, None)
        without_half = tuple(row.get(k) if k not in SCORE_FIELDS[2:4] else None for k in SCORE_FIELDS)
        if not consistent(without_half):
            for field in SCORE_FIELDS[4:]:
                row.pop(field, None)
        if not consistent(tuple(row.get(k) for k in SCORE_FIELDS)):
            for field in SCORE_FIELDS[2:4]:
                row.pop(field, None)
    if previous:
        for field, value in zip(SCORE_FIELDS, previous, strict=True):
            if value is not None and (field in SCORE_FIELDS[4:] or (awarded and field in SCORE_FIELDS[2:4])):
                row.setdefault(field, None)
        if awarded:
            row.update(computed_shootout=None, decided_on_penalties=None)


def _confirmed_extra_time(row, scores):
    """A first link needs an explicit bridge from the stored result to the final."""
    from .panna.reconcile import _aet_scores_compatible

    final = row.get("home_score"), row.get("away_score")
    regulation = row.get("home_score_90"), row.get("away_score_90")
    extra = row.get("home_score_et"), row.get("away_score_et")
    return regulation == scores[:2] and extra == final and _aet_scores_compatible(
        *final, *scores[:2],
        pa_hht=row.get("home_score_ht"), pa_aht=row.get("away_score_ht"),
        opta_hht=scores[2], opta_aht=scores[3],
        pa_h90=regulation[0], pa_a90=regulation[1], opta_h90=scores[4], opta_a90=scores[5],
        pa_het=extra[0], pa_aet=extra[1], opta_het=scores[6], opta_aet=scores[7],
        pa_hpen=row.get("home_penalty_score"), pa_apen=row.get("away_penalty_score"),
        opta_hpen=scores[8], opta_apen=scores[9],
    )


def dirty_scope_order(kind, player, team):
    """The one order in which a transaction touches an edition's rows of ops.dirty_scopes.
    The collector marks them and the calculator clears them in this order: two transactions
    that take the same rows in the same order cannot wait on each other in a cycle (they
    did, about once every ten minutes, while the calculator cleared them oldest first)."""
    return (kind, player or 0, team or 0)


class StoreError(RuntimeError):
    """Messages are codes, never provider values or SQL rejected-row details."""


class _RelockMatches(Exception):
    """Internal restart signal to re-acquire expanded core.matches locks in ascending numeric id order."""

    def __init__(self, mids):
        super().__init__("relock")
        self.mids = set(mids)


# Order matters: "Quarter-final" is a knockout round, not the final.
_STAGES = (
    (r"\b(qualif\w*|preliminary|prelim\w*)\b", "qualifying"),
    (r"\b(play-?offs?|barrage\w*)\b", "playoff"),
    (r"\b(group|groupe|league phase|phase de ligue)\b", "group"),
    (
        r"(\bround of \d+|\b1/\d+|\bquarter|\bsemi|\bhuiti\w*|\bquarts?\b|\bdemi\w*|\bseizi\w*|\bknockout)",
        "knockout",
    ),
    (r"\b(final|finale)\b", "final"),
)


def round_stage(name):
    """Stage of a round from its provider name; a plain matchday is a regular round."""
    plain = name.lower()
    for pattern, stage in _STAGES:
        if re.search(pattern, plain):
            return stage
    return "regular"


# A database restart (memory recovery, resize) can replace the host without closing its
# connections: with the system's defaults a task then waits about two hours on a dead
# socket (9 November 2026: the worker and the backfill stayed 40 minutes without one
# call after a recovery). With these the loss is seen within a minute and raises
# psycopg.OperationalError, which worker.keep_running answers by reconnecting.
CONNECTION = {
    "connect_timeout": 10,
    "keepalives": 1,
    "keepalives_idle": 30,
    "keepalives_interval": 10,
    "keepalives_count": 3,
    "tcp_user_timeout": 60000,  # ms a sent query may stay unacknowledged
    # Disable psycopg v3 auto-prepared statements (default threshold=5): long-lived worker sessions
    # run against 18 season-partitioned tables and otherwise retain cached plans/relcache in backend RAM
    # indefinitely, driving swap usage on db.t4g.medium (GH #340 / PERF-BDD-1).
    "prepare_threshold": None,
}


def _connection_kwargs(dsn=None, *, connect_timeout=None, options=None):
    kwargs = dict(CONNECTION)
    if connect_timeout is not None:
        kwargs["connect_timeout"] = connect_timeout
    option_parts = []
    if dsn:
        dsn_opts = parse_qs(urlparse(dsn).query).get("options", [])
        option_parts.extend(part.strip() for part in dsn_opts if part and part.strip())
    existing = kwargs.get("options")
    if existing:
        option_parts.append(existing.strip())
    if options:
        option_parts.append(options.strip())
    if option_parts:
        kwargs["options"] = " ".join(option_parts)
    return kwargs


def connect_local(dsn, *, connect_timeout=None, options=None):
    parsed = urlparse(dsn)
    if (
        parsed.scheme not in ("postgres", "postgresql")
        or parsed.hostname not in ("127.0.0.1", "localhost", "::1")
        or not re.fullmatch(r"/vega_v2_[a-z0-9_]+", parsed.path)
        or parsed.query
    ):
        raise StoreError("LOCAL_V2_DATABASE_REQUIRED")
    return psycopg.connect(dsn, autocommit=True, **_connection_kwargs(dsn, connect_timeout=connect_timeout, options=options))


def connect(dsn, *, connect_timeout=None, options=None):
    """Local DSN for development; a remote one only for a vega_v2 database over TLS.

    Lives in store.py (full-deploy routed by deploy_components.py) so both worker and live ingestor
    stay aligned and preserve any DSN-level PostgreSQL options before applying caller overrides.
    """
    parsed = urlparse(dsn)
    if parsed.hostname in ("127.0.0.1", "localhost", "::1"):
        return connect_local(dsn, connect_timeout=connect_timeout, options=options)
    mode = parse_qs(parsed.query).get("sslmode", [""])[0]
    if (
        parsed.scheme not in ("postgres", "postgresql")
        or not parsed.path.startswith("/vega_v2")
        or mode not in ("require", "verify-ca", "verify-full")
    ):
        raise StoreError("TLS_VEGA_V2_DATABASE_REQUIRED")
    return psycopg.connect(dsn, autocommit=True, **_connection_kwargs(dsn, connect_timeout=connect_timeout, options=options))


# A migration marked `-- vega:brief-lock` applied while the services run: its whole transaction, waits included, ends by
# then (docs/audits/2026-12-25/FAILURE_MODES_BRIEF_LOCK.md). Under the read API's 8 s: most reads that wait for it still answer.
BRIEF_LOCK_SECONDS = 6


class BriefLockError(RuntimeError):
    """A file given as `brief` was not applied: its name; the database's error is the cause."""


def migrate(conn, *, vector=False, brief=frozenset()):
    """Apply immutable checksummed migrations; never touch an existing legacy schema.

    Each file commits on its own: a value added to an enum (ALTER TYPE ... ADD VALUE)
    can only be used once that transaction has committed, so a later file may rely on
    it. A failing file rolls back alone and stops the run. On a new database, the
    files up to the one creating ops.schema_migrations run as one transaction.
    A file named in `brief` holds its locks for BRIEF_LOCK_SECONDS at most and fails as BriefLockError.
    """
    directory = Path(__file__).resolve().parents[1] / "sql"
    files = sorted(
        p for p in directory.glob("*.sql") if vector or "vector_optional" not in p.name
    )
    sources = [(p.name, p.read_text(encoding="utf-8")) for p in files]
    lock = "SELECT pg_advisory_xact_lock(hashtextextended('vega_v2_migrate',0))"
    table = "SELECT to_regclass('ops.schema_migrations')"
    with conn.transaction():
        conn.execute("SET LOCAL lock_timeout = '3s'")
        conn.execute(lock)
        if not conn.execute(table).fetchone()[0]:
            if conn.execute(
                "SELECT 1 FROM pg_namespace WHERE nspname IN ('core','agg','ops')"
            ).fetchone():
                raise StoreError("UNMANAGED_SCHEMA")
            done = []
            for name, source in sources:
                conn.execute(source)
                done.append((name, hashlib.sha256(source.encode()).digest()))
                if conn.execute(table).fetchone()[0]:
                    break
            for version, checksum in done:
                conn.execute(
                    "INSERT INTO ops.schema_migrations(version,checksum) VALUES(%s,%s)",
                    (version, checksum),
                )
    for name, source in sources:
        checksum = hashlib.sha256(source.encode()).digest()
        try:
            with conn.transaction():
                conn.execute("SET LOCAL lock_timeout = '3s'")
                conn.execute(lock)
                applied = conn.execute(
                    "SELECT checksum FROM ops.schema_migrations WHERE version=%s", (name,)
                ).fetchone()
                if applied:
                    if bytes(applied[0]) != checksum:
                        raise StoreError("MIGRATION_CHECKSUM_CHANGED")
                    continue
                if name in brief:
                    conn.execute(f"SET LOCAL transaction_timeout = '{BRIEF_LOCK_SECONDS}s'")
                conn.execute(source)
                conn.execute(
                    "INSERT INTO ops.schema_migrations(version,checksum) VALUES(%s,%s)",
                    (name, checksum),
                )
        except psycopg.Error as error:
            if name not in brief:
                raise
            raise BriefLockError(name) from error
    # The tables the read API's views and functions read, tracked again when the map is older than the schema (182,
    # FAILURE_MODES_OPTIMISATIONS.md GH137A): a table a later migration adds to a read gets its triggers, and a tracking
    # that failed is made again by the next run. A run that applied nothing to an up-to-date map tracks nothing (and
    # needs no privilege of the owner).
    with conn.transaction():
        conn.execute("SET LOCAL lock_timeout = '3s'")
        conn.execute(lock)
        if (conn.execute("SELECT to_regprocedure('ops.data_tracking_stale()')").fetchone()[0]
                and conn.execute("SELECT ops.data_tracking_stale()").fetchone()[0]):
            conn.execute("SELECT ops.track_data_changes()")


def digest(batch):
    # JSON is a transient canonical serializer for a hash, never a stored response.
    def encode(value):
        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
            default=lambda x: (
                x.isoformat() if isinstance(x, (date, datetime)) else str(x)
            ),
        )

    # Row ordering has no SQL meaning. Events/shots retain explicit sequence keys.
    value = {
        "coverage": batch.coverage,
        "rows": {table: sorted(rows, key=encode) for table, rows in batch.rows.items()},
    }
    return hashlib.sha256(encode(value).encode()).digest()


class Store:
    def __init__(self, conn):
        self.conn = conn
        self._versions = set()
        self._dirty_queue = set()
        self._fetch_log_months = set()
        self._cache_stack = []
        self.columns = {}
        for table, col in conn.execute(
            "SELECT table_name,column_name FROM information_schema.columns WHERE table_schema='core'"
        ):
            self.columns.setdefault(table, set()).add(col)
        self.partitions = [
            r[0]
            for r in conn.execute(
                "SELECT c.relname FROM pg_partitioned_table p JOIN pg_class c ON c.oid=p.partrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='core'"
            )
        ]
        self._has_provenance = bool(
            conn.execute("SELECT to_regclass('ops.family_provenance')").fetchone()[0]
        )
        self._has_identity_review = bool(
            conn.execute("SELECT to_regclass('ops.identity_review')").fetchone()[0]
        )
        # Catalog OIDs are safe during a rolling upgrade, including the interval
        # between 232 and 233 when the collector lacks ml_shadow schema USAGE.
        self._has_ml_observations = conn.execute(
            """SELECT count(*)=2 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
               WHERE n.nspname='ml_shadow' AND c.relname IN ('fixture_schedule_revisions','lineup_observations')
                 AND has_schema_privilege(n.oid,'USAGE') AND has_table_privilege(c.oid,'INSERT')
                 AND has_table_privilege(c.oid,'SELECT')"""
        ).fetchone()[0]

    @contextlib.contextmanager
    def _observation_savepoint(self, family):
        """Keep fixture ordering under the existing lock, but isolate shadow errors and contention."""
        try:
            with self.conn.transaction():
                old_lock, old_statement = self.conn.execute(
                    "SELECT current_setting('lock_timeout'), current_setting('statement_timeout')"
                ).fetchone()
                self.conn.execute("SET LOCAL lock_timeout='100ms'; SET LOCAL statement_timeout='500ms'")
                yield
                self.conn.execute(
                    "SELECT set_config('lock_timeout',%s,true), set_config('statement_timeout',%s,true)",
                    (old_lock, old_statement),
                )
        except (psycopg.Error, ValueError, RuntimeError) as error:
            if self.conn.closed:
                raise
            logging.getLogger(__name__).warning("Observation capture failed family=%s error=%s", family,
                                                getattr(error, "sqlstate", None) or type(error).__name__)

    @contextlib.contextmanager
    def _tx_cache(self):
        """Savepoint-safe transaction-scoped cache frame (discarded on rollback, merged on commit)."""
        frame = {"resolve": {}, "key_current": {}, "countries": set(), "assets": {}, "opta": {},
                 "player_spellings": {}}
        self._cache_stack.append(frame)
        try:
            yield frame
            # Flush before commit, while the key and entity locks still hold.
            # One statement covers a whole lineup, even on a fingerprint hit.
            if frame["player_spellings"]:
                self._write_spellings(frame["player_spellings"])
        except BaseException:
            self._cache_stack.pop()
            raise
        else:
            self._cache_stack.pop()
            if self._cache_stack:
                parent = self._cache_stack[-1]
                parent["resolve"].update(frame["resolve"])
                parent["key_current"].update(frame["key_current"])
                parent["countries"].update(frame["countries"])
                parent["assets"].update(frame["assets"])
                parent["opta"].update(frame["opta"])

    def _cache_get(self, bucket, key):
        for frame in reversed(self._cache_stack):
            if key in frame[bucket]:
                return True, frame[bucket][key]
        return False, None

    def _cache_set(self, bucket, key, value):
        if self._cache_stack:
            self._cache_stack[-1][bucket][key] = value

    def _cache_has_country(self, code):
        return any(code in frame["countries"] for frame in reversed(self._cache_stack))

    def _cache_add_country(self, code):
        if self._cache_stack:
            self._cache_stack[-1]["countries"].add(code)

    def _is_opta_entity(self, kind, ident):
        if kind not in ("team", "player", "match") or not self._has_provenance:
            return False
        hit, val = self._cache_get("opta", (kind, ident))
        if hit:
            return val
        val = bool(
            self.conn.execute(
                "SELECT 1 FROM core.provider_ids WHERE entity_type=%s AND entity_id=%s AND provider='opta' AND is_current",
                (kind, ident),
            ).fetchone()
        )
        self._cache_set("opta", (kind, ident), val)
        return val

    def _family_owned_by_opta(self, mid, family):
        if not self._has_provenance:
            return False
        return bool(
            self.conn.execute(
                "SELECT 1 FROM ops.family_provenance WHERE match_id=%s AND family=%s AND provider='opta'",
                (mid, family),
            ).fetchone()
        )

    def _match_opta_only_competition(self, row):
        """Attach PitchAPI to an unambiguous Opta-only competition instead of creating a duplicate (PN-41)."""
        if not self._has_provenance:
            return None
        name = row.get("name")
        if not isinstance(name, str) or not name.strip():
            return None
        from .sources import normalize

        norm = normalize(name)
        country = row.get("country_code")
        kind = row.get("kind")
        candidates = self.conn.execute(
            """SELECT c.id, c.name, c.country_code, c.kind::text
               FROM core.competitions c
               JOIN core.provider_ids p ON p.entity_type='competition' AND p.entity_id=c.id AND p.provider='opta' AND p.is_current
               WHERE NOT EXISTS (SELECT 1 FROM core.provider_ids x WHERE x.entity_type='competition' AND x.entity_id=c.id AND x.provider='pitchapi')"""
        ).fetchall()
        hits = []
        for cid, cname, ccountry, ckind in candidates:
            # Two unrelated names can both lose every letter during transliteration.
            if norm:
                if normalize(cname) != norm:
                    continue
            elif cname != name or not any(ch.isalnum() for ch in name):
                continue
            if kind and ckind and kind != ckind:
                continue
            if country and ccountry and country != ccountry:
                continue
            if not country and ccountry and not ccountry.startswith("INT") and ccountry not in ("EUR", "WLD"):
                continue
            hits.append(cid)
        return hits[0] if len(hits) == 1 else None

    def _match_opta_only_team(self, row):
        """Attach PitchAPI to an unambiguous Opta-only team instead of creating a duplicate (PN-10, PN-44)."""
        if not self._has_provenance:
            return None
        name = row.get("name")
        if not isinstance(name, str) or not name.strip():
            return None
        from .panna.reconcile import _WOMENS_NAME_RE, _is_youth_name, _name_keys

        keys, core_name, forms = _name_keys(name)
        is_youth = _is_youth_name(name)
        is_womens = bool(_WOMENS_NAME_RE.search(name))
        country = row.get("country_code")
        national = row.get("is_national")
        candidates = self.conn.execute(
            """SELECT t.id, t.name, t.country_code, coalesce(t.is_national, false)
               FROM core.teams t
               JOIN core.provider_ids p ON p.entity_type='team' AND p.entity_id=t.id AND p.provider='opta' AND p.is_current
               WHERE t.merged_into IS NULL
                 AND NOT EXISTS (SELECT 1 FROM core.provider_ids x WHERE x.entity_type='team' AND x.entity_id=t.id AND x.provider='pitchapi')"""
        ).fetchall()
        exact_hits, core_hits = set(), set()
        for tid, tname, tcountry, tnat in candidates:
            if national is not None and bool(national) != tnat:
                continue
            if not tnat and country and tcountry and country != tcountry:
                continue
            if is_youth != _is_youth_name(tname):
                continue
            if is_womens != bool(_WOMENS_NAME_RE.search(tname or "")):
                continue
            tkeys, tcore, tforms = _name_keys(tname)
            # Never match a plain name ("Liverpool") to a differently prefixed club ("AFC Liverpool", "SC Wolves").
            generic_forms = frozenset({"fc", "fk", "cf"})
            forms_compatible = (
                (not forms or forms <= (tforms | generic_forms))
                and (not tforms or tforms <= (forms | generic_forms))
                and (not forms or not tforms or forms <= tforms or tforms <= forms)
            )
            if keys & tkeys and forms_compatible:
                exact_hits.add(tid)
            elif core_name and tcore == core_name and forms_compatible:
                core_hits.add(tid)
        if len(exact_hits) == 1:
            return next(iter(exact_hits))
        if not exact_hits and len(core_hits) == 1:
            return next(iter(core_hits))
        return None

    def _flag_cross_provider_match_collision(self, mid, competition_season_id, sid, key, row=None):
        """Queue deduplicated CROSS_PROVIDER_DUPLICATE_MATCH when a PitchAPI-only match converges onto an Opta-only match (PN-109)."""
        if not self._has_provenance or not self._has_identity_review:
            return 0
        # Verify current provider bindings on the persisted match row (never rely on core.matches.source proxy).
        cur_provs = {
            str(r[0])
            for r in self.conn.execute(
                """SELECT provider::text FROM core.provider_ids
                   WHERE entity_type = 'match' AND entity_id = %s AND is_current""",
                (mid,),
            ).fetchall()
        }
        if "pitchapi" not in cur_provs or "opta" in cur_provs:
            return 0
        persisted = self.conn.execute(
            """SELECT home_team_id, away_team_id, match_date, home_score, away_score
               FROM core.matches WHERE id = %s""",
            (mid,),
        ).fetchone()
        if not persisted:
            return 0
        htid, atid, mday, hs, as_ = persisted
        if isinstance(mday, datetime):
            mday = mday.date()
        elif isinstance(mday, str):
            try:
                mday = date.fromisoformat(mday[:10])
            except ValueError:
                return 0
        if not htid or not atid or not isinstance(mday, date):
            return 0
        has_team_merge = "merged_into" in self.columns.get("teams", ())
        if has_team_merge:
            rows = self.conn.execute(
                """SELECT m.id, m.home_score, m.away_score
                   FROM core.matches m
                   JOIN core.provider_ids op
                     ON op.entity_type = 'match' AND op.provider = 'opta' AND op.entity_id = m.id AND op.is_current
                   LEFT JOIN core.teams th ON th.id = m.home_team_id
                   LEFT JOIN core.teams ta ON ta.id = m.away_team_id
                   WHERE m.competition_season_id = %s AND m.season_id = %s
                     AND m.id <> %s
                     AND coalesce(th.merged_into, m.home_team_id) = %s
                     AND coalesce(ta.merged_into, m.away_team_id) = %s
                     AND m.match_date IS NOT NULL
                     AND abs(m.match_date - %s::date) <= 2
                     AND NOT EXISTS (
                       SELECT 1 FROM core.provider_ids pa
                       WHERE pa.entity_type = 'match' AND pa.provider = 'pitchapi' AND pa.entity_id = m.id AND pa.is_current
                     )""",
                (competition_season_id, sid, mid, htid, atid, mday),
            ).fetchall()
        else:
            rows = self.conn.execute(
                """SELECT m.id, m.home_score, m.away_score
                   FROM core.matches m
                   JOIN core.provider_ids op
                     ON op.entity_type = 'match' AND op.provider = 'opta' AND op.entity_id = m.id AND op.is_current
                   WHERE m.competition_season_id = %s AND m.season_id = %s
                     AND m.id <> %s
                     AND m.home_team_id = %s AND m.away_team_id = %s
                     AND m.match_date IS NOT NULL
                     AND abs(m.match_date - %s::date) <= 2
                     AND NOT EXISTS (
                       SELECT 1 FROM core.provider_ids pa
                       WHERE pa.entity_type = 'match' AND pa.provider = 'pitchapi' AND pa.entity_id = m.id AND pa.is_current
                     )""",
                (competition_season_id, sid, mid, htid, atid, mday),
            ).fetchall()
        hits = [
            int(omid)
            for omid, em_hs, em_as in rows
            if (hs is None or em_hs is None or hs == em_hs)
            and (as_ is None or em_as is None or as_ == em_as)
        ]
        if len(hits) != 1:
            return 0
        opta_mid = hits[0]
        self.conn.execute(
            """INSERT INTO ops.identity_review(
                 entity_type, provider, provider_key, provider_name, candidate_entity_ids, reason, context, status, updated_at
               ) VALUES ('match', 'pitchapi', %s, %s, %s, 'CROSS_PROVIDER_DUPLICATE_MATCH', %s, 'pending', now())
               ON CONFLICT (entity_type, provider, provider_key) DO UPDATE SET
                 provider_name = EXCLUDED.provider_name,
                 candidate_entity_ids = EXCLUDED.candidate_entity_ids,
                 reason = EXCLUDED.reason,
                 context = EXCLUDED.context,
                 updated_at = now()
               WHERE ops.identity_review.status = 'pending'""",
            (
                key,
                f"match:{mid}",
                sorted({int(mid), int(opta_mid)}),
                f"edition={competition_season_id};date={mday};pitchapi_mid={mid};opta_mid={opta_mid}",
            ),
        )
        return 1

    def _flag_same_provider_team_split(self, competition_season_id, sid, team_ids):
        """Queue deduplicated SAME_PROVIDER_TEAM_SPLIT when a PitchAPI team shares >= 2 identical (side, opponent)
        slots within 3 days (at least one unplayed scoreless ghost per slot) with a single other active PitchAPI team
        in the same edition without ever playing head-to-head (PN-110)."""
        if not team_ids or not self._has_provenance or not self._has_identity_review:
            return 0
        has_merge = "merged_into" in self.columns.get("teams", ())
        merge_filter = "AND t2.merged_into IS NULL" if has_merge else ""
        flagged = 0
        for tid in sorted(int(t) for t in team_ids if t):
            p_row = self.conn.execute(
                """SELECT p.provider_key, t.name
                   FROM core.provider_ids p
                   JOIN core.teams t ON t.id = p.entity_id
                   WHERE p.entity_type = 'team' AND p.provider = 'pitchapi'
                     AND p.entity_id = %s AND p.is_current""",
                (tid,),
            ).fetchone()
            if not p_row:
                continue
            pkey, tname = str(p_row[0]), str(p_row[1] or f"team:{tid}")
            overlaps = self.conn.execute(
                f"""WITH slots AS (
                      SELECT home_team_id AS tid, 'H' AS side, away_team_id AS opp,
                             match_date,
                             (status IN ('not_started', 'postponed', 'canceled')
                              AND home_score IS NULL AND away_score IS NULL
                              AND home_score_ht IS NULL AND away_score_ht IS NULL
                              AND home_score_90 IS NULL AND away_score_90 IS NULL
                              AND home_score_et IS NULL AND away_score_et IS NULL
                              AND home_penalty_score IS NULL AND away_penalty_score IS NULL) AS is_ghost
                      FROM core.matches
                      WHERE competition_season_id = %s AND season_id = %s
                        AND home_team_id IS NOT NULL AND away_team_id IS NOT NULL
                        AND match_date IS NOT NULL
                      UNION ALL
                      SELECT away_team_id AS tid, 'A' AS side, home_team_id AS opp,
                             match_date,
                             (status IN ('not_started', 'postponed', 'canceled')
                              AND home_score IS NULL AND away_score IS NULL
                              AND home_score_ht IS NULL AND away_score_ht IS NULL
                              AND home_score_90 IS NULL AND away_score_90 IS NULL
                              AND home_score_et IS NULL AND away_score_et IS NULL
                              AND home_penalty_score IS NULL AND away_penalty_score IS NULL) AS is_ghost
                      FROM core.matches
                      WHERE competition_season_id = %s AND season_id = %s
                        AND home_team_id IS NOT NULL AND away_team_id IS NOT NULL
                        AND match_date IS NOT NULL
                    )
                    SELECT s2.tid, count(DISTINCT (s1.side, s1.opp)) AS shared_slots
                    FROM slots s1
                    JOIN slots s2
                      ON s2.side = s1.side AND s2.opp = s1.opp AND s2.tid <> s1.tid
                     AND abs(s1.match_date - s2.match_date) <= 3
                     AND (s1.is_ghost OR s2.is_ghost)
                    JOIN core.teams t2 ON t2.id = s2.tid
                    JOIN core.provider_ids p2
                      ON p2.entity_type = 'team' AND p2.provider = 'pitchapi' AND p2.entity_id = s2.tid AND p2.is_current
                    WHERE s1.tid = %s {merge_filter}
                      AND NOT EXISTS (
                        SELECT 1 FROM core.matches h2h
                        WHERE h2h.competition_season_id = %s AND h2h.season_id = %s
                          AND ((h2h.home_team_id = %s AND h2h.away_team_id = s2.tid)
                               OR (h2h.home_team_id = s2.tid AND h2h.away_team_id = %s))
                      )
                    GROUP BY s2.tid
                    HAVING count(DISTINCT (s1.side, s1.opp)) >= 2
                    ORDER BY shared_slots DESC, s2.tid ASC""",
                (competition_season_id, sid, competition_season_id, sid, tid, competition_season_id, sid, tid, tid),
            ).fetchall()
            if not overlaps:
                continue
            if len(overlaps) > 1 and int(overlaps[0][1]) == int(overlaps[1][1]):
                continue
            other_tid, shared_cnt = int(overlaps[0][0]), int(overlaps[0][1])
            self.conn.execute(
                """INSERT INTO ops.identity_review(
                     entity_type, provider, provider_key, provider_name, candidate_entity_ids, reason, context, status, updated_at
                   ) VALUES ('team', 'pitchapi', %s, %s, %s, 'SAME_PROVIDER_TEAM_SPLIT', %s, 'pending', now())
                   ON CONFLICT (entity_type, provider, provider_key) DO UPDATE SET
                     provider_name = EXCLUDED.provider_name,
                     candidate_entity_ids = EXCLUDED.candidate_entity_ids,
                     reason = EXCLUDED.reason,
                     context = EXCLUDED.context,
                     updated_at = now()
                   WHERE ops.identity_review.status = 'pending'""",
                (
                    pkey,
                    tname,
                    sorted({other_tid, tid}),
                    f"edition={competition_season_id};shared_slots={shared_cnt};existing_tid={other_tid};new_tid={tid}",
                ),
            )
            flagged += 1
        return flagged

    def _calendar_fixtures(self, edition, sid, prepared):
        """Find exact dates before score matching and keep reversed fixtures out of other legs.

        Check the whole page once under the edition lock. A score filter would miss extra
        time, and an Opta key can already have a different PitchAPI key on its fixture.
        """
        fresh = {i: (key, r) for i, key, r, _, bound in prepared if not bound}
        if not fresh or not self._has_provenance:
            return {}, {}, set()
        probes = [(i, r.get("match_date"), r.get("home_team_id"), r.get("away_team_id"))
                  for i, (_, r) in fresh.items()]
        home, away = "m.home_team_id", "m.away_team_id"
        if "merged_into" in self.columns.get("teams", ()):
            home, away = "coalesce(h.merged_into,m.home_team_id)", "coalesce(a.merged_into,m.away_team_id)"
        direct, opposite, reserved = {}, {}, set()
        for index, mid, ordered, same_day in self.conn.execute(
            f"""SELECT p.idx,m.id,{home}=p.home,m.match_date=p.day
                FROM unnest(%s::integer[],%s::date[],%s::integer[],%s::integer[]) AS p(idx,day,home,away)
                JOIN core.matches m ON m.competition_season_id=%s AND m.season_id=%s
                                   AND m.match_date BETWEEN p.day-2 AND p.day+2
                JOIN core.teams h ON h.id=m.home_team_id
                JOIN core.teams a ON a.id=m.away_team_id
                JOIN core.provider_ids op ON op.entity_type='match' AND op.entity_id=m.id
                                         AND op.provider IN ('opta','pitchapi') AND op.is_current
                WHERE p.home<>p.away AND (
                    (op.provider='opta' AND {home}=p.away AND {away}=p.home)
                    OR (m.match_date=p.day AND m.status IN ('finished','awarded')
                        AND {home}=p.home AND {away}=p.away))""",
            (*map(list, zip(*probes)), edition, sid),
        ):
            if same_day and fresh[index][1].get("status") == "finished":
                reserved.add(mid)
                if ordered:
                    direct.setdefault(index, set()).add(mid)
            if not ordered:
                opposite.setdefault(index, []).append((mid, same_day))
        conflicts, exact = {}, {}
        for index, (key, row) in fresh.items():
            candidates = direct.get(index, set())
            inverted = [m for m, same_day in opposite.get(index, ()) if same_day or not candidates]
            # A second mention on this page can name the earlier leg. Hold the entire key.
            if inverted or len(candidates) > 1:
                conflicts.setdefault(key, (row, []))[1].extend([*inverted, *candidates])
            elif candidates:
                exact[index] = next(iter(candidates))
        if self._has_identity_review:
            # Nor can a later page containing only the older leg resolve an open conflict.
            for (key,) in self.conn.execute(
                """SELECT provider_key FROM ops.identity_review
                   WHERE entity_type='match' AND provider='pitchapi' AND provider_key=ANY(%s)
                     AND reason='MATCH_LINK_CONFLICT' AND status IN ('pending','ignored')""",
                ([key for key, _ in fresh.values()],),
            ):
                conflicts[key] = None
        return conflicts, exact, reserved

    def _hold_fixture_sides(self, key, row, candidates):
        """Hold this row only. Leave existing review decisions and unrelated pending cases alone."""
        if self._has_identity_review:
            self.conn.execute(
                """INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,
                                                   candidate_entity_ids,reason,context)
                   VALUES ('match','pitchapi',%s,%s,%s,'MATCH_LINK_CONFLICT',%s)
                   ON CONFLICT (entity_type,provider,provider_key) DO NOTHING""",
                (key, f"{row.get('home_team_id')} vs {row.get('away_team_id')}", sorted(set(candidates)),
                 f"fixture sides, edition={row['competition_season_id']}, date={row.get('match_date')}"),
            )

    def _align_opta_sides(self, mid, current, row, source, incoming_day):
        """Only an already bound match with two current, exact club keys may report in reverse."""
        _, sid, home, away, _, day = current[:6]
        if (current[:2] != (row["competition_season_id"], row["season_id"])
                or (day is not None and incoming_day is not None and day != incoming_day)
                or (row.get("status") == "finished" and (day is None or incoming_day is None))
                or (row.get("home_team_id"), row.get("away_team_id")) != (away, home)):
            return False
        for club, expected in (("home_team_id", away), ("away_team_id", home)):
            linked, _, active = self._resolve_entry_with_current("team", source.get(club))
            if not active or linked != expected:
                return False
        if self.conn.execute(
            """SELECT 1 FROM core.archive_match_attestations WHERE match_id=%s AND season_id=%s
               UNION ALL SELECT 1 FROM core.team_side_corrections WHERE match_id=%s
               UNION ALL SELECT 1 FROM (
                   SELECT entity_type,provider_key FROM ops.identity_guard_blocks WHERE provider='pitchapi'
                   UNION ALL SELECT entity_type,provider_key FROM ops.identity_review
                             WHERE provider='pitchapi' AND status='ignored'
               ) blocked WHERE (entity_type='match' AND provider_key=%s)
                            OR (entity_type='team' AND provider_key IN (%s,%s))
               LIMIT 1""",
            (mid, sid, mid, source["id"], source["home_team_id"], source["away_team_id"]),
        ).fetchone():
            return False
        # Do not let half of a score pair combine with an earlier observation.
        for phase in SCORE_PHASES:
            left, right = f"home_{phase}", f"away_{phase}"
            h, a = row.get(left), row.get(right)
            if (h is None) != (a is None):
                return False
            if phase == "penalty_score" and h is not None and h == a and row.get("status") == "finished":
                return False
            if h is not None:
                row[left], row[right] = a, h
        # Extra time is cumulative, so its score and the final must name the same result.
        if (row.get("home_score_et") is not None and row.get("home_score") is not None
                and (row["home_score_et"], row["away_score_et"]) != (row["home_score"], row["away_score"])):
            return False
        row["home_team_id"], row["away_team_id"] = home, away
        return True

    def _match_opta_only_match(self, competition_season_id, sid, row):
        """Attach PitchAPI to an unambiguous Opta-only match in the same edition instead of duplicating (PN-44)."""
        if not self._has_provenance:
            return None
        htid = row.get("home_team_id")
        atid = row.get("away_team_id")
        mday = row.get("match_date")
        if isinstance(mday, str):
            try:
                mday = date.fromisoformat(mday[:10])
            except ValueError:
                return None
        if not htid or not atid or not isinstance(mday, date):
            return None
        status = row.get("status")
        hs = row.get("home_score")
        as_ = row.get("away_score")
        has_team_merge = "merged_into" in self.columns.get("teams", ())
        if has_team_merge:
            candidates = self.conn.execute(
                """SELECT m.id, m.match_date, m.home_score, m.away_score, m.status::text
                   FROM core.matches m
                   JOIN core.provider_ids op
                     ON op.entity_type='match' AND op.entity_id=m.id AND op.provider='opta' AND op.is_current
                   LEFT JOIN core.teams th ON th.id = m.home_team_id
                   LEFT JOIN core.teams ta ON ta.id = m.away_team_id
                   WHERE m.competition_season_id = %s AND m.season_id = %s
                     AND coalesce(th.merged_into, m.home_team_id) = %s
                     AND coalesce(ta.merged_into, m.away_team_id) = %s
                     AND m.match_date IS NOT NULL
                     AND NOT EXISTS (
                       SELECT 1 FROM core.provider_ids pa
                       WHERE pa.entity_type='match' AND pa.entity_id=m.id AND pa.provider='pitchapi'
                     )""",
                (competition_season_id, sid, htid, atid),
            ).fetchall()
        else:
            candidates = self.conn.execute(
                """SELECT m.id, m.match_date, m.home_score, m.away_score, m.status::text
                   FROM core.matches m
                   JOIN core.provider_ids op
                     ON op.entity_type='match' AND op.entity_id=m.id AND op.provider='opta' AND op.is_current
                   WHERE m.competition_season_id = %s AND m.season_id = %s
                     AND m.home_team_id = %s AND m.away_team_id = %s
                     AND m.match_date IS NOT NULL
                     AND NOT EXISTS (
                       SELECT 1 FROM core.provider_ids pa
                       WHERE pa.entity_type='match' AND pa.entity_id=m.id AND pa.provider='pitchapi'
                     )""",
                (competition_season_id, sid, htid, atid),
            ).fetchall()
        if not candidates:
            return None

        # Also resolve the exact row during the pre-lock pass. The score is
        # checked against all periods under lock before the key can be claimed.
        if status == "finished":
            exact = [mid for mid, day, _, _, state in candidates if day == mday and state in COUNTED_STATUSES]
            if exact:
                return exact[0] if len(exact) == 1 else None

        def _scores_compatible(em_hs, em_as):
            return (
                (hs is None or em_hs is None or hs == em_hs)
                and (as_ is None or em_as is None or as_ == em_as)
            )

        unplayed = {"not_started", "postponed"}
        tier1 = [
            mid for mid, em_day, em_hs, em_as, _em_st in candidates
            if abs((mday - em_day).days) <= 2 and _scores_compatible(em_hs, em_as)
        ]
        if len(tier1) == 1:
            return tier1[0]
        if len(tier1) > 1:
            return None
        tier2 = [
            mid for mid, em_day, em_hs, em_as, _em_st in candidates
            if abs((mday - em_day).days) <= 14
            and hs is not None and as_ is not None and (em_hs, em_as) == (hs, as_)
        ]
        if len(tier2) == 1:
            return tier2[0]
        if len(tier2) > 1:
            return None
        tier3 = [
            mid for mid, em_day, em_hs, em_as, em_st in candidates
            if abs((mday - em_day).days) <= 21
            and status in unplayed and em_st in unplayed
            and _scores_compatible(em_hs, em_as)
        ]
        return tier3[0] if len(tier3) == 1 else None

    def _match_existing_pitchapi_match(self, competition_season_id, sid, row):
        """Find an unambiguous existing PitchAPI match for the same fixture to prevent PitchAPI-vs-PitchAPI duplicates (PN-48)."""
        htid = row.get("home_team_id")
        atid = row.get("away_team_id")
        mday = row.get("match_date")
        if isinstance(mday, str):
            try:
                mday = date.fromisoformat(mday[:10])
            except ValueError:
                return None
        if not htid or not atid or not isinstance(mday, date):
            return None
        status = row.get("status")
        hs = row.get("home_score")
        as_ = row.get("away_score")
        has_team_merge = "merged_into" in self.columns.get("teams", ())
        if has_team_merge:
            candidates = self.conn.execute(
                """SELECT m.id, m.match_date, m.home_score, m.away_score, m.status::text
                   FROM core.matches m
                   JOIN core.provider_ids pa
                     ON pa.entity_type='match' AND pa.entity_id=m.id AND pa.provider='pitchapi' AND pa.is_current
                   LEFT JOIN core.teams th ON th.id = m.home_team_id
                   LEFT JOIN core.teams ta ON ta.id = m.away_team_id
                   WHERE m.competition_season_id = %s AND m.season_id = %s
                     AND coalesce(th.merged_into, m.home_team_id) = %s
                     AND coalesce(ta.merged_into, m.away_team_id) = %s
                     AND m.match_date IS NOT NULL""",
                (competition_season_id, sid, htid, atid),
            ).fetchall()
        else:
            candidates = self.conn.execute(
                """SELECT m.id, m.match_date, m.home_score, m.away_score, m.status::text
                   FROM core.matches m
                   JOIN core.provider_ids pa
                     ON pa.entity_type='match' AND pa.entity_id=m.id AND pa.provider='pitchapi' AND pa.is_current
                   WHERE m.competition_season_id = %s AND m.season_id = %s
                     AND m.home_team_id = %s AND m.away_team_id = %s
                     AND m.match_date IS NOT NULL""",
                (competition_season_id, sid, htid, atid),
            ).fetchall()
        if not candidates:
            return None

        def _scores_compatible(em_hs, em_as):
            return (
                (hs is None or em_hs is None or hs == em_hs)
                and (as_ is None or em_as is None or as_ == em_as)
            )

        # Rule A: exact same day (unless both finished with conflicting scores)
        same_day = [
            (mid, em_st) for mid, em_day, em_hs, em_as, em_st in candidates
            if mday == em_day and not (status == "finished" and em_st == "finished" and not _scores_compatible(em_hs, em_as))
        ]
        if len(same_day) == 1:
            return same_day[0]
        if len(same_day) > 1:
            return None
        # Rule B: ±2 days shift when scores are compatible and NOT both finished
        close_2d = [
            (mid, em_st) for mid, em_day, em_hs, em_as, em_st in candidates
            if abs((mday - em_day).days) <= 2
            and _scores_compatible(em_hs, em_as)
            and not (status == "finished" and em_st == "finished")
        ]
        return close_2d[0] if len(close_2d) == 1 else None

    def _resolve_entry_with_current(self, kind, key):
        """Resolve a PitchAPI provider key (following merged_into on teams/players), its Opta flag, and whether the key is current."""
        if key is None:
            return None, False, True
        hit, cached = self._cache_get("resolve", (kind, key))
        cur_hit, cached_cur = self._cache_get("key_current", (kind, key))
        if hit and cur_hit:
            if kind in ("team", "player", "match") and self._has_provenance:
                opta_hit, is_opta = self._cache_get("opta", (kind, cached))
                if not opta_hit:
                    is_opta = self._is_opta_entity(kind, cached)
                return cached, is_opta, bool(cached_cur)
            return cached, False, bool(cached_cur)
        # Coaches, referees and venues have only a name at PitchAPI: that name is their
        # provider key, so homonyms can later be split by another source (Wikidata QID).
        table = ENTITY_TABLE.get(kind)
        follow_merge = kind in ("team", "player") and "merged_into" in self.columns.get(table, ())
        if kind in ("team", "player", "match") and self._has_provenance:
            if follow_merge:
                row = self.conn.execute(
                    sql.SQL(
                        """SELECT coalesce(e.merged_into, p.entity_id) AS resolved_id,
                                  EXISTS(SELECT 1 FROM core.provider_ids o
                                         WHERE o.entity_type = p.entity_type
                                           AND o.entity_id = coalesce(e.merged_into, p.entity_id)
                                           AND o.provider = 'opta' AND o.is_current),
                                  (p.is_current AND e.merged_into IS NULL)
                           FROM core.provider_ids p
                           LEFT JOIN core.{} e ON e.id = p.entity_id
                           WHERE p.entity_type=%s AND p.provider='pitchapi' AND p.provider_key=%s"""
                    ).format(sql.Identifier(table)),
                    (kind, key),
                ).fetchone()
            else:
                row = self.conn.execute(
                    """SELECT entity_id,
                              EXISTS(SELECT 1 FROM core.provider_ids o
                                     WHERE o.entity_type = core.provider_ids.entity_type
                                       AND o.entity_id = core.provider_ids.entity_id
                                       AND o.provider = 'opta' AND o.is_current),
                              is_current
                       FROM core.provider_ids WHERE entity_type=%s AND provider='pitchapi' AND provider_key=%s""",
                    (kind, key),
                ).fetchone()
            if not row:
                raise StoreError("UNRESOLVED_REFERENCE")
            ident, is_opta, is_cur = row[0], bool(row[1]), bool(row[2])
            self._cache_set("resolve", (kind, key), ident)
            self._cache_set("key_current", (kind, key), is_cur)
            self._cache_set("opta", (kind, ident), is_opta)
            return ident, is_opta, is_cur
        if follow_merge:
            row = self.conn.execute(
                sql.SQL(
                    """SELECT coalesce(e.merged_into, p.entity_id), (p.is_current AND e.merged_into IS NULL)
                       FROM core.provider_ids p
                       LEFT JOIN core.{} e ON e.id = p.entity_id
                       WHERE p.entity_type=%s AND p.provider='pitchapi' AND p.provider_key=%s"""
                ).format(sql.Identifier(table)),
                (kind, key),
            ).fetchone()
        else:
            row = self.conn.execute(
                "SELECT entity_id, is_current FROM core.provider_ids WHERE entity_type=%s AND provider='pitchapi' AND provider_key=%s",
                (kind, key),
            ).fetchone()
        if not row:
            raise StoreError("UNRESOLVED_REFERENCE")
        ident, is_cur = row[0], bool(row[1])
        self._cache_set("resolve", (kind, key), ident)
        self._cache_set("key_current", (kind, key), is_cur)
        return ident, False, is_cur

    def _resolve_entry(self, kind, key):
        """Resolve a PitchAPI provider key (following merged_into on teams/players) and its Opta flag."""
        ident, is_opta, _ = self._resolve_entry_with_current(kind, key)
        return ident, is_opta

    def resolve(self, kind, key):
        ident, _ = self._resolve_entry(kind, key)
        return ident

    def has(self, kind, key):
        try:
            self.resolve(kind, key)
            return True
        except StoreError:
            return False

    def _write_spellings(self, spellings, kind="player"):
        from .sources import team_name_key

        ids, names = zip(*spellings)
        keys = [team_name_key(name) for name in names] if kind == "team" else None
        self.conn.execute(
            """INSERT INTO core.entity_names(entity_type, entity_id, name, normalized, kind, source)
               SELECT %s, id, name, coalesce(team_key, lower(name)), 'source_spelling', 'pitchapi'
               FROM unnest(%s::integer[], %s::text[], %s::text[]) AS observed(id, name, team_key)
               ON CONFLICT DO NOTHING""",
            (kind, list(ids), list(names), keys),
        )

    def _reference_row(self, kind, key, fields):
        """The columns that a provider reference gives its entity, its picture aside."""
        table = ENTITY_TABLE[kind]
        row = {
            k: v
            for k, v in fields.items()
            if k in self.columns[table] and k not in ("id", "updated_at")
        }
        if kind == "competition" and key in COMPETITION_COUNTRIES and "country_code" in self.columns[table]:
            row["country_code"] = COMPETITION_COUNTRIES[key]
        if (
            kind == "player"
            and isinstance(row.get("name"), str)
            and not row["name"].strip()
        ):
            row["name"] = None
        for name in ("shirt_number", "position_id"):
            if name in row:
                row[name] = number(row[name], "smallint")
        return row

    def entity(self, kind, key, fields):
        if kind == "match":
            return
        table = ENTITY_TABLE[kind]
        self.conn.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
            ("pitchapi:" + kind + ":" + key,),
        )
        row = self._reference_row(kind, key, fields)
        if row.get("country_code"):
            cc = row["country_code"]
            if not self._cache_has_country(cc):
                self.conn.execute(
                    "INSERT INTO core.countries(code) VALUES(%s) ON CONFLICT DO NOTHING",
                    (cc,),
                )
                self._cache_add_country(cc)
        if fields.get("image_url") and kind in ("competition", "team", "player"):
            asset_kind, col = ENTITY_ASSET[kind]
            url = fields["image_url"]
            hit, aid = self._cache_get("assets", url)
            if not hit:
                # Bloat-free upsert (#161): DO NOTHING avoids heap UPDATE + dead tuples on conflict.
                # If a concurrent uncommitted insert wins the conflict, the CTE's earlier snapshot
                # returns 0 rows; a fresh-statement SELECT immediately sees the committed row.
                row_aid = self.conn.execute(
                    """WITH ins AS (
                         INSERT INTO core.assets(kind,source_url) VALUES(%s,%s)
                         ON CONFLICT(source_url) DO NOTHING RETURNING id
                       )
                       SELECT id FROM ins
                       UNION ALL
                       SELECT id FROM core.assets WHERE source_url=%s
                       LIMIT 1""",
                    (asset_kind, url, url),
                ).fetchone()
                if row_aid is None:
                    row_aid = self.conn.execute(
                        "SELECT id FROM core.assets WHERE source_url=%s",
                        (url,),
                    ).fetchone()
                aid = row_aid[0]
                self._cache_set("assets", url, aid)
            row[col] = aid
        try:
            ident, is_opta, key_is_current = self._resolve_entry_with_current(kind, key)
        except StoreError:
            ident, is_opta, key_is_current = None, False, True
        if ident is not None and not key_is_current:
            # PN-56j: A retired (is_current=false) PitchAPI key resolves read-only without overwriting live entity metadata!
            self._cache_set("resolve", (kind, key), ident)
            self._cache_set("key_current", (kind, key), False)
            return ident
        linked_existing_opta = False
        if ident is None and kind == "team":
            matched = self._match_opta_only_team(row)
            if matched is not None:
                ident = matched
                linked_existing_opta = True
                is_opta = True
                self._cache_set("opta", ("team", ident), True)
                self.conn.execute(
                    "INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES('team','pitchapi',%s,%s) ON CONFLICT DO NOTHING",
                    (key, ident),
                )
        elif ident is None and kind == "competition":
            matched = self._match_opta_only_competition(row)
            if matched is not None:
                ident = matched
                linked_existing_opta = True
                self.conn.execute(
                    "INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES('competition','pitchapi',%s,%s) ON CONFLICT DO NOTHING",
                    (key, ident),
                )
        was_new = ident is None or linked_existing_opta
        changed = was_new
        if ident is None:
            if kind == "player" and row.get("name") is None:
                # An observed provider ID is a fact even if its profile is absent.
                row["name"] = None
            elif not isinstance(row.get("name"), str) or not row["name"].strip():
                raise StoreError("REFERENCE_NAME_REQUIRED")
            keys = list(row)
            ident = self.conn.execute(
                sql.SQL("INSERT INTO core.{} ({}) VALUES ({}) RETURNING id").format(
                    sql.Identifier(table),
                    sql.SQL(",").join(map(sql.Identifier, keys)),
                    sql.SQL(",").join(sql.Placeholder() for _ in keys),
                ),
                list(row.values()),
            ).fetchone()[0]
            self.conn.execute(
                "INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES(%s,'pitchapi',%s,%s)",
                (kind, key, ident),
            )
            self._cache_set("opta", (kind, ident), False)
        elif row:
            # Omitted metadata is preserved; explicit source null remains null except required name.
            if row.get("name", True) is None:
                row.pop("name")
            # PN-56p / Fable R4 P1-1 / VAGUE2-4: Lock the entity row FOR NO KEY UPDATE AND read merged_into +
            # existing column values in ONE SELECT (compatible with FK FOR KEY SHARE from concurrent ranking COPYs,
            # while still serializing against repair FOR NO KEY UPDATE / FOR UPDATE and merged_into updates!),
            # then reverify live PitchAPI key authority + Opta ownership in ONE combined provider_ids SELECT!
            follow_merge = kind in ("team", "player") and "merged_into" in self.columns.get(table, ())
            cols = list(row)
            select_cols = [sql.Identifier("id")]
            if follow_merge:
                select_cols.append(sql.Identifier("merged_into"))
            select_cols.extend(map(sql.Identifier, cols))
            locked_ent = self.conn.execute(
                sql.SQL("SELECT {} FROM core.{} WHERE id=%s FOR NO KEY UPDATE").format(
                    sql.SQL(",").join(select_cols),
                    sql.Identifier(table),
                ),
                (ident,),
            ).fetchone()
            if locked_ent is None:
                self._cache_set("key_current", (kind, key), False)
                return ident
            if follow_merge and locked_ent[1] is not None:
                resolved = locked_ent[1]
                self._cache_set("resolve", (kind, key), resolved)
                self._cache_set("key_current", (kind, key), False)
                return resolved
            existing_map = dict(zip(cols, locked_ent[2 if follow_merge else 1 :]))
            check_opta = kind in ("team", "player") and self._has_provenance
            if check_opta:
                live_key = self.conn.execute(
                    """SELECT p.entity_id,
                              p.is_current,
                              EXISTS(
                                SELECT 1 FROM core.provider_ids o
                                WHERE o.entity_type = p.entity_type
                                  AND o.entity_id = p.entity_id
                                  AND o.provider = 'opta' AND o.is_current
                              )
                       FROM core.provider_ids p
                       WHERE p.entity_type=%s AND p.provider='pitchapi' AND p.provider_key=%s""",
                    (kind, key),
                ).fetchone()
            else:
                live_key = self.conn.execute(
                    "SELECT p.entity_id, p.is_current, false FROM core.provider_ids p WHERE p.entity_type=%s AND p.provider='pitchapi' AND p.provider_key=%s",
                    (kind, key),
                ).fetchone()
            if live_key is None or live_key[0] != ident or not live_key[1]:
                resolved = ident
                resolved_cur = False
                if live_key is not None:
                    resolved = live_key[0]
                    if follow_merge and resolved != ident:
                        m_row = self.conn.execute(
                            sql.SQL("SELECT coalesce(merged_into, id), (merged_into IS NULL) FROM core.{} WHERE id=%s").format(
                                sql.Identifier(table)
                            ),
                            (resolved,),
                        ).fetchone()
                        if m_row:
                            resolved = m_row[0]
                            resolved_cur = bool(live_key[1] and m_row[1])
                    elif resolved != ident:
                        resolved_cur = bool(live_key[1])
                self._cache_set("resolve", (kind, key), resolved)
                self._cache_set("key_current", (kind, key), resolved_cur)
                return resolved
            if check_opta:
                is_opta = bool(live_key[2])
                self._cache_set("opta", (kind, ident), is_opta)
            else:
                is_opta = False
            if is_opta:
                # PN-09: Opta canonical name & populated fields prevail over PitchAPI; record PitchAPI spelling.
                pitch_name = row.pop("name", None)
                if isinstance(pitch_name, str) and pitch_name.strip():
                    self._write_spellings([(ident, pitch_name.strip())], kind)
            if row:
                updates = {}
                for col_name, new_val in row.items():
                    cur_val = existing_map[col_name]
                    if is_opta and cur_val is not None:
                        continue
                    if new_val != cur_val:
                        updates[col_name] = new_val
                if updates:
                    changed = True
                    self.conn.execute(
                        sql.SQL(
                            "UPDATE core.{} SET {},updated_at=now() WHERE id=%s"
                        ).format(
                            sql.Identifier(table),
                            sql.SQL(",").join(
                                sql.SQL("{}=%s").format(sql.Identifier(k))
                                for k in updates
                            ),
                        ),
                        [*updates.values(), ident],
                    )
        # A current PitchAPI-only player can acquire an Opta link later.
        # Keep the actual incoming spelling even if the display name was
        # unchanged. Retired and merged keys returned before this point.
        if kind == "player" and not is_opta and isinstance(row.get("name"), str) and row["name"].strip():
            spelling = (ident, row["name"].strip())
            if self._cache_stack:
                self._cache_stack[-1]["player_spellings"][spelling] = None
            else:
                self._write_spellings([spelling])
        self._cache_set("resolve", (kind, key), ident)
        self._cache_set("key_current", (kind, key), True)
        if changed and kind in ("team", "player", "competition"):
            if kind != "competition":
                self._bump(kind, ident)
            else:
                for (edition,) in self.conn.execute(
                    "SELECT id FROM core.competition_seasons WHERE competition_id=%s",
                    (ident,),
                ):
                    self._bump("competition_season", edition)
            self._bump("home", 1)
        if was_new and kind in ("team", "player"):
            from .profiles import queue_first_seen

            queue_first_seen(self.conn, kind, ident)
        return ident

    def references(self, batch):
        grouped = {}
        for ref in batch.references:
            if ref.entity_type == "match":
                continue
            key = ref.provider_key or ref.natural_name
            if key is None:
                continue
            fields = grouped.setdefault((ref.entity_type, key), {})
            fields.update({k: v for k, v in ref.fields.items() if v is not None})
            if ref.natural_name:
                fields["name"] = ref.natural_name
        items = sorted(grouped.items())
        # Acquire per-key advisory locks in sorted (kind, key) order first, then pre-lock existing
        # entity rows in ascending numeric id order per kind to prevent AB/BA deadlocks against repair.
        keys_by_kind = {}
        if items:
            # One statement: unnest hands the keys over, and so locks them, in that order.
            self.conn.execute(
                "SELECT count(pg_advisory_xact_lock(hashtextextended(k,0))) FROM unnest(%s::text[]) AS u(k)",
                (["pitchapi:" + kind + ":" + key for (kind, key), _ in items],),
            )
        for (kind, key), fields in items:
            if fields:
                keys_by_kind.setdefault(kind, []).append(key)
        locked = {}
        for kind, kind_keys in sorted(keys_by_kind.items()):
            table = ENTITY_TABLE.get(kind)
            if not table:
                continue
            follow_merge = kind in ("team", "player") and "merged_into" in self.columns.get(table, ())
            if follow_merge:
                resolved_ids = sorted({
                    r[0]
                    for r in self.conn.execute(
                        sql.SQL(
                            """SELECT DISTINCT coalesce(e.merged_into, p.entity_id)
                               FROM core.provider_ids p
                               LEFT JOIN core.{} e ON e.id = p.entity_id
                               WHERE p.entity_type=%s AND p.provider='pitchapi'
                                 AND p.provider_key = ANY(%s) AND p.is_current"""
                        ).format(sql.Identifier(table)),
                        (kind, kind_keys),
                    ).fetchall()
                    if r[0] is not None
                })
            else:
                resolved_ids = sorted({
                    r[0]
                    for r in self.conn.execute(
                        """SELECT DISTINCT entity_id
                           FROM core.provider_ids
                           WHERE entity_type=%s AND provider='pitchapi'
                             AND provider_key = ANY(%s) AND is_current""",
                        (kind, kind_keys),
                    ).fetchall()
                    if r[0] is not None
                })
            if resolved_ids:
                self.conn.execute(
                    sql.SQL("SELECT id FROM core.{} WHERE id = ANY(%s) ORDER BY id FOR NO KEY UPDATE").format(
                        sql.Identifier(table)
                    ),
                    (resolved_ids,),
                )
                locked[kind] = set(resolved_ids)
        known = self._known_references(items, locked)
        for (kind, key), fields in items:
            if (kind, key) not in known:
                self.entity(kind, key, fields)

    def _known_references(self, items, locked):
        """The references that say nothing new, read together: entity() has nothing to write for them.

        Every detail of a match names the same clubs and players, nearly always as they already
        stand. Call it with the keys and rows of references() locked: what it reads after them
        cannot change before the commit. Any doubt (new, retired or merged key, value or picture
        that differs) leaves the reference to entity().
        """
        by_kind = {}
        for (kind, key), fields in items:
            by_kind.setdefault(kind, {})[key] = fields
        urls = sorted({
            fields["image_url"]
            for (kind, _), fields in items
            if kind in ENTITY_ASSET and isinstance(fields.get("image_url"), str) and fields["image_url"]
        })
        assets = dict(self.conn.execute(
            "SELECT source_url, id FROM core.assets WHERE source_url = ANY(%s)", (urls,)
        ).fetchall()) if urls else {}
        for url, aid in assets.items():
            self._cache_set("assets", url, aid)
        known = set()
        for kind, refs in sorted(by_kind.items()):
            table = ENTITY_TABLE[kind]
            check_opta = kind in ("team", "player") and self._has_provenance
            rows = {}
            for key, fields in refs.items():
                row = self._reference_row(kind, key, fields)
                if fields.get("image_url") and kind in ENTITY_ASSET:
                    if fields["image_url"] not in assets:
                        continue
                    row[ENTITY_ASSET[kind][1]] = assets[fields["image_url"]]
                rows[key] = row
            cols = sorted({col for row in rows.values() for col in row})
            merges = kind in ("team", "player") and "merged_into" in self.columns.get(table, ())
            held = self.conn.execute(
                sql.SQL(
                    """SELECT p.provider_key, p.entity_id, {opta}{cols}
                       FROM core.provider_ids p JOIN core.{table} e ON e.id = p.entity_id
                       WHERE p.entity_type=%s AND p.provider='pitchapi' AND p.provider_key = ANY(%s)
                         AND p.is_current{live}"""
                ).format(
                    opta=sql.SQL(
                        """EXISTS(SELECT 1 FROM core.provider_ids o
                                  WHERE o.entity_type = p.entity_type AND o.entity_id = p.entity_id
                                    AND o.provider = 'opta' AND o.is_current)"""
                        if check_opta else "false"
                    ),
                    cols=sql.SQL("").join(sql.SQL(", e.{}").format(sql.Identifier(col)) for col in cols),
                    table=sql.Identifier(table),
                    live=sql.SQL(" AND e.merged_into IS NULL" if merges else ""),
                ),
                (kind, list(rows)),
            ).fetchall() if rows else ()
            spellings = []
            for key, ident, is_opta, *values in sorted(held):
                row = rows[key]
                if row and ident not in locked.get(kind, ()):
                    continue
                now = dict(zip(cols, values))
                name = row.pop("name", None)
                if name is not None and not is_opta and name != now["name"]:
                    continue
                # Opta's values prevail over PitchAPI's, which only fill the empty ones.
                if any(value != now[col] and not (is_opta and now[col] is not None and col != "country_code")
                       for col, value in row.items()):
                    continue
                known.add((kind, key))
                self._cache_set("resolve", (kind, key), ident)
                self._cache_set("key_current", (kind, key), True)
                if check_opta:
                    self._cache_set("opta", (kind, ident), is_opta)
                if isinstance(name, str) and name.strip() and (is_opta or kind == "player"):
                    if is_opta or not self._cache_stack:
                        spellings.append((ident, name.strip()))
                    else:
                        self._cache_stack[-1]["player_spellings"][(ident, name.strip())] = None
            if spellings:
                self._write_spellings(spellings, kind)
        return known

    def season(self, label):
        """Create an Agonetic season ("YYYY/YYYY+1", id = start year) and its partitions."""
        sid = season_id(label)
        if sid is None:
            raise StoreError("INVALID_SEASON")
        self.conn.execute(
            "INSERT INTO core.seasons(id,label) VALUES(%s,%s) ON CONFLICT(id) DO NOTHING",
            (sid, label),
        )
        archive = sid <= LAST_ARCHIVE_SEASON
        suffix = "archive" if archive else f"s{sid}"
        # One catalog read instead of one DDL per partitioned table when all exist
        # (the weekly league catalogue names thousands of editions).
        if self.conn.execute(
            "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='core' AND c.relname=ANY(%s)",
            ([f"{table}_{suffix}" for table in self.partitions],),
        ).fetchone()[0] == len(self.partitions):
            return sid
        # One partition per season since 2021/2022, one shared partition for the
        # archives; created by the tables' owner (017_roles.sql).
        self.conn.execute("SELECT core.ensure_season_partitions(%s)", (sid,))
        return sid

    def _edition_label(self, competition_id, native_label):
        found = self.conn.execute(
            "SELECT c.name,p.provider_key FROM core.competitions c LEFT JOIN core.provider_ids p ON p.entity_type='competition' AND p.provider='pitchapi' AND p.entity_id=c.id AND p.is_current WHERE c.id=%s",
            (competition_id,),
        ).fetchone()
        name, key = found if found else (None, None)
        label = sporting_season(native_label, key, name)
        if label is None:
            raise StoreError("INVALID_SEASON")
        return label

    def known_edition(self, competition_id, native_label):
        sid = season_id(self._edition_label(competition_id, native_label))
        return self._edition_id(competition_id, sid)

    def _edition_id(self, competition_id, sid):
        row = self.conn.execute(
            "SELECT id FROM core.competition_seasons WHERE competition_id=%s AND season_id=%s",
            (competition_id, sid),
        ).fetchone()
        return row[0] if row else None

    def edition(self, competition_id, native_label):
        """A provider edition becomes a competition-season of its Agonetic sporting season."""
        sid = self.season(self._edition_label(competition_id, native_label))
        row = self.conn.execute(
            """INSERT INTO core.competition_seasons AS existing(competition_id,season_id,native_label)
               VALUES(%s,%s,%s)
               ON CONFLICT(competition_id,season_id) DO UPDATE SET native_label=EXCLUDED.native_label
               WHERE existing.native_label IS DISTINCT FROM EXCLUDED.native_label RETURNING id""",
            (competition_id, sid, native_label),
        ).fetchone()
        return (row[0] if row else self._edition_id(competition_id, sid)), sid

    def round(self, competition_season_id, name):
        """A matchday, cup round or group stage, keyed by its name within the edition."""
        if not isinstance(name, str) or not name.strip():
            return None
        name = name.strip()
        return self.conn.execute(
            "INSERT INTO core.rounds(competition_season_id,name,stage) VALUES(%s,%s,%s) ON CONFLICT(competition_season_id,name) DO UPDATE SET name=EXCLUDED.name RETURNING id",
            (competition_season_id, name, round_stage(name)),
        ).fetchone()[0]

    def _row(self, row):
        return {
            k: self.resolve(FOREIGN_KIND[k], v) if k in FOREIGN_KIND else v
            for k, v in row.items()
        }

    def _bump(self, kind, ident):
        self._versions.add((kind, ident))

    def _flush_versions(self):
        # Acquire shared version rows only after all entity locks. Otherwise a
        # worker holding home could wait on an entity held by a home waiter.
        # One statement for a match's fifty rows, written in this order.
        versions = sorted(self._versions)
        if versions:
            self.conn.execute(
                """INSERT INTO ops.resource_versions(resource_kind,resource_id)
                   SELECT v.kind::ops.resource_kind, v.id FROM unnest(%s::text[],%s::integer[]) WITH ORDINALITY AS v(kind,id,n) ORDER BY v.n
                   ON CONFLICT(resource_kind,resource_id) DO UPDATE SET version=ops.resource_versions.version+1,updated_at=now()""",
                ([kind for kind, _ in versions], [ident for _, ident in versions]),
            )
        self._versions.clear()

    def _scopes(self, mid, tables, *, season_id):
        scopes = set()
        for table in tables:
            cols = self.columns[table]
            if "team_id" not in cols:
                continue
            select = (
                "player_id,team_id" if "player_id" in cols else "NULL::integer,team_id"
            )
            scopes.update(
                self.conn.execute(
                    sql.SQL(
                        "SELECT DISTINCT "
                        + select
                        + " FROM core.{} WHERE season_id=%s AND match_id=%s"
                    ).format(sql.Identifier(table)),
                    (season_id, mid),
                )
            )
        return scopes

    def _resolve_team_readonly(self, key, ref_fields=None):
        """Read-only PitchAPI team lookup (following merged_into or Opta natural match) without taking entity locks."""
        if not key:
            return None
        has_merge = "merged_into" in self.columns.get("teams", ())
        if has_merge:
            row = self.conn.execute(
                """SELECT coalesce(t.merged_into, p.entity_id)
                   FROM core.provider_ids p
                   LEFT JOIN core.teams t ON t.id = p.entity_id
                   WHERE p.entity_type='team' AND p.provider='pitchapi' AND p.provider_key=%s""",
                (key,),
            ).fetchone()
        else:
            row = self.conn.execute(
                "SELECT entity_id FROM core.provider_ids WHERE entity_type='team' AND provider='pitchapi' AND provider_key=%s",
                (key,),
            ).fetchone()
        if row and row[0] is not None:
            return row[0]
        if ref_fields:
            return self._match_opta_only_team(ref_fields)
        return None

    def _dirty(self, mid, edition, scopes, *, edition_wide=True, kinds=_BOTH):
        self._bump("match", mid)
        self._bump("competition_season", edition)
        self._bump("home", 1)
        targets = {("competition_season", None, None)} if edition_wide else set()
        for player, team in scopes:
            if team:
                if "team_season" in kinds:
                    targets.add(("team_season", None, team))
                self._bump("team", team)
            if player and team:
                if "player_season" in kinds:
                    targets.add(("player_season", player, team))
                self._bump("player", player)
        for kind, player, team in targets:
            self._dirty_queue.add((edition, kind, player, team))

    def _own_edition(self, edition):
        """Neither an archive nor a cup of another source: the calculator keeps its table on a pass by club."""
        return self.conn.execute(
            "SELECT archive_key IS NULL AND cup_key IS NULL FROM core.competition_seasons WHERE id=%s", (edition,)
        ).fetchone()[0]

    def _flush_dirty_scopes(self):
        # Astra R5 P1-2: Flush ops.dirty_scopes in strictly sorted (competition_season_id, kind, player, team)
        # order BEFORE _flush_versions(), matching the universal lock hierarchy across Store, ownership, & reconcile!
        scopes = sorted(self._dirty_queue, key=lambda item: (item[0], dirty_scope_order(item[1], item[2], item[3])))
        if scopes:
            self.conn.execute(
                """INSERT INTO ops.dirty_scopes(scope_kind,player_id,team_id,competition_season_id)
                   SELECT q.kind::ops.scope_kind, q.player, q.team, q.edition
                   FROM unnest(%s::integer[],%s::text[],%s::integer[],%s::integer[]) WITH ORDINALITY AS q(edition,kind,player,team,n) ORDER BY q.n
                   ON CONFLICT(scope_kind,player_id,team_id,competition_season_id,cohort_id) DO UPDATE SET revision=ops.dirty_scopes.revision+1,queued_at=now()""",
                [list(column) for column in zip(*scopes)],
            )
        self._dirty_queue.clear()

    def _unknown(self, family, batch):
        for path in sorted(batch.unknown_paths):
            self.conn.execute(
                "INSERT INTO ops.unknown_fields(family,field_path) VALUES(%s,%s) ON CONFLICT(family,field_path) DO UPDATE SET last_seen_at=now(),occurrences=ops.unknown_fields.occurrences+1",
                (family, path),
            )

    def save_references(self, batch, *, family="league"):
        with self.conn.transaction(), self._tx_cache():
            self._versions.clear()
            self._unknown(family, batch)
            self.references(batch)
            for table, rows in batch.rows.items():
                kind = {
                    "core.competitions": "competition",
                    "core.teams": "team",
                    "core.players": "player",
                }.get(table)
                if kind:
                    for row in rows:
                        self.entity(kind, row["id"], row)
                elif table == "core.competition_seasons":
                    for row in rows:
                        competition = self.resolve("competition", row["competition_id"])
                        edition, _ = self.edition(competition, row["native_label"])
                        if row.get("is_current"):
                            self.conn.execute(
                                "UPDATE core.competition_seasons SET is_current = (id = %s) WHERE competition_id = %s AND is_current IS DISTINCT FROM (id = %s)",
                                (edition, competition, edition),
                            )
                else:
                    raise StoreError("UNEXPECTED_REFERENCE_TABLE")
            self._flush_versions()

    def save_matches(self, batch, competition_season_id, *, family="summary"):
        """Catalogue/summary match anchors, with explicit season identity."""
        extra_lock_mids = set()
        for attempt in range(6):
            try:
                return self._save_matches_once(
                    batch,
                    competition_season_id,
                    family=family,
                    extra_lock_mids=extra_lock_mids,
                    can_relock=(attempt < 5),
                )
            except _RelockMatches as relock:
                extra_lock_mids = relock.mids
        raise StoreError("MATCH_LOCK_ORDER_RETRY_EXHAUSTED")

    def _save_matches_once(self, batch, competition_season_id, *, family="summary", extra_lock_mids=(), can_relock=True):
        with self.conn.transaction(), self._tx_cache():
            self._versions.clear()
            self._dirty_queue.clear()
            self._unknown(family, batch)
            # PN-48: Acquire shared edition lock FIRST (BEFORE locking any core.matches row) to prevent
            # AB/BA deadlocks against Opta reconcile_matches and repair_duplicate_entities!
            self.conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                (f"fixture_ed:{competition_season_id}",),
            )
            raw_sources = list(batch.rows.get("core.matches", []))
            match_keys = sorted({source["id"] for source in raw_sources})
            for mk in match_keys:
                self.conn.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                    ("pitchapi:match:" + mk,),
                )
            # The provider edition is compared with the edition it was stored under,
            # not with the Agonetic season label (a calendar-year "2026" is 2026/2027).
            sid, competition_id, label = self.conn.execute(
                "SELECT cs.season_id,cs.competition_id,cs.native_label FROM core.competition_seasons cs WHERE cs.id=%s",
                (competition_season_id,),
            ).fetchone()
            locked_mids = set()
            reviewed = None
            if match_keys:
                # Astra R4 P1-2 + R5 P1-1: Resolve BOTH existing provider-key bindings AND natural-match
                # candidates (Opta-only & existing PitchAPI duplicates) BEFORE acquiring ANY core.matches row lock,
                # then lock the complete ascending numeric ID set (ORDER BY id FOR UPDATE)!
                resolved_mids = set(extra_lock_mids)
                bound_keys = set()
                for pkey, mid_b in self.conn.execute(
                    """SELECT p.provider_key, m.id
                       FROM core.matches m
                       JOIN core.provider_ids p
                         ON p.entity_type='match' AND p.provider='pitchapi' AND p.entity_id=m.id
                       WHERE p.provider_key = ANY(%s)""",
                    (match_keys,),
                ).fetchall():
                    resolved_mids.add(mid_b)
                    bound_keys.add(pkey)
                if self._has_provenance and len(bound_keys) < len(match_keys):
                    # The edition lock covers new keys. Include its reviewed meetings
                    # even when the provider has yet to supply its first team references.
                    reviewed = ReviewedMeetings(self.conn, competition_season_id)
                    resolved_mids.update(reviewed.ids)
                ref_teams = {}
                for ref in batch.references:
                    if ref.entity_type == "team":
                        rk = ref.provider_key or ref.natural_name
                        if rk is not None:
                            rf = ref_teams.setdefault(rk, {})
                            rf.update({k: v for k, v in ref.fields.items() if v is not None})
                            if ref.natural_name:
                                rf["name"] = ref.natural_name
                for source in raw_sources:
                    if source["id"] in bound_keys:
                        continue
                    ht_key = source.get("home_team_id")
                    at_key = source.get("away_team_id")
                    ht_id = self._resolve_team_readonly(ht_key, ref_teams.get(ht_key))
                    at_id = self._resolve_team_readonly(at_key, ref_teams.get(at_key))
                    if ht_id and at_id:
                        probe = {
                            "home_team_id": ht_id,
                            "away_team_id": at_id,
                            "match_date": source.get("match_date"),
                            "status": source.get("status"),
                            "home_score": source.get("home_score"),
                            "away_score": source.get("away_score"),
                        }
                        om = self._match_opta_only_match(competition_season_id, sid, probe)
                        if om is not None:
                            resolved_mids.add(om)
                        pm = self._match_existing_pitchapi_match(competition_season_id, sid, probe)
                        if pm is not None:
                            resolved_mids.add(pm[0])
                if resolved_mids:
                    sorted_mids = sorted(resolved_mids)
                    self.conn.execute(
                        "SELECT id FROM core.matches WHERE id = ANY(%s) ORDER BY id FOR UPDATE",
                        (sorted_mids,),
                    )
                    locked_mids = set(sorted_mids)
            self.references(batch)
            prepared = []
            # One edition and one attempt only. The first occurrence locks the round until
            # commit, so later fixtures can reuse its id without rewriting the same name.
            round_ids = {}
            for orig_idx, source in enumerate(raw_sources):
                key = source["id"]
                if (
                    source.get("provider_season") is not None
                    and source["provider_season"] != label
                ):
                    raise StoreError("MATCH_SEASON_CHANGED")
                if (
                    source.get("provider_competition_id")
                    and self.resolve("competition", source["provider_competition_id"])
                    != competition_id
                ):
                    raise StoreError("MATCH_COMPETITION_CHANGED")
                row = self._row(
                    {
                        k: v
                        for k, v in source.items()
                        if k
                        not in (
                            "id",
                            "provider_season",
                            "provider_competition_id",
                            "round_name",
                        )
                    }
                )
                # Never join a new score to its opponent from an older report.
                # A missing optional phase does not invalidate a complete final.
                if row.get("status") == "awarded" and row.get("home_score") is None:
                    continue
                if row.get("status") in (None, "finished", "awarded") and (
                    (row.get("home_score") is None) != (row.get("away_score") is None)
                ):
                    continue
                for phase in SCORE_PHASES:
                    home, away = f"home_{phase}", f"away_{phase}"
                    if (home in row) != (away in row) or (row.get(home) is None) != (row.get(away) is None):
                        row.pop(home, None)
                        row.pop(away, None)
                if "round_name" in source:
                    name = source["round_name"]
                    name = name.strip() if isinstance(name, str) else ""
                    if name and name not in round_ids:
                        locked = self.conn.execute(
                            "SELECT id FROM core.rounds WHERE competition_season_id=%s AND name=%s FOR UPDATE",
                            (competition_season_id, name),
                        ).fetchone()
                        # A concurrent insert on a miss still goes through the conflict handler.
                        round_ids[name] = locked[0] if locked else self.round(competition_season_id, name)
                    row["round_id"] = round_ids.get(name)
                row.update(
                    competition_season_id=competition_season_id,
                    season_id=sid,
                    source="pitchapi",
                )
                existing_key = self.conn.execute(
                    "SELECT entity_id, is_current FROM core.provider_ids WHERE entity_type='match' AND provider='pitchapi' AND provider_key=%s",
                    (key,),
                ).fetchone()
                prepared.append((orig_idx, key, row, source, existing_key))

            # Astra R6 lock_alias #2 + Claude R6 P2: If self.references(batch) or concurrent commits exposed ANY
            # existing match NOT already prelocked BEFORE references(), restart from the top of the transaction BEFORE
            # locking any core.matches row while holding entity/advisory locks from references()!
            if can_relock:
                post_ref_mids = set()
                for _orig_idx, _key, row, _source, existing_key in prepared:
                    if existing_key is not None:
                        post_ref_mids.add(existing_key[0])
                    else:
                        om = self._match_opta_only_match(competition_season_id, sid, row)
                        if om is not None:
                            post_ref_mids.add(om)
                        pm = self._match_existing_pitchapi_match(competition_season_id, sid, row)
                        if pm is not None:
                            post_ref_mids.add(pm[0])
                if post_ref_mids - locked_mids:
                    raise _RelockMatches(locked_mids | post_ref_mids)

            # Deterministic same-batch ordering: existing current DB keys first, then smallest new key (order-independent!).
            prepared.sort(key=lambda item: (0 if (item[4] and item[4][1]) else (1 if item[4] else 2), item[1], item[0]))
            ids_out = [None] * len(raw_sources)
            split_check_teams = set()
            collision_checks = []
            conflicts_by_key, exact, reserved = self._calendar_fixtures(competition_season_id, sid, prepared)
            for orig_idx, key, row, source, _pre_existing in prepared:
                key_row = self.conn.execute(
                    "SELECT entity_id, is_current FROM core.provider_ids WHERE entity_type='match' AND provider='pitchapi' AND provider_key=%s",
                    (key,),
                ).fetchone()
                if key_row is not None:
                    mid = key_row[0]
                    if can_relock and mid not in locked_mids:
                        raise _RelockMatches(locked_mids | {mid})
                    locked_mids.add(mid)
                    is_current_key = bool(key_row[1])
                    if not is_current_key:
                        # PN-48: Historical alias keys resolve cleanly without overwriting canonical match — EXCEPT
                        # when the canonical match is stuck on postponed/not_started and this alias carries an
                        # authoritative status progression (postponed -> active, or not_started -> in_play/finished)!
                        incoming_status = row.get("status")
                        promoted_alias = False
                        if incoming_status in ("not_started", "in_play", "finished"):
                            locked = self.conn.execute(
                                "SELECT id, status::text, match_date, home_team_id, away_team_id FROM core.matches WHERE id=%s FOR UPDATE",
                                (mid,),
                            ).fetchone()
                            if locked and None not in locked[3:] and (
                                    row.get("home_team_id") == locked[4] or row.get("away_team_id") == locked[3]):
                                # An obsolete alias does not prove a change of sides or a new current key.
                                self._hold_fixture_sides(key, row, [mid])
                                ids_out[orig_idx] = mid
                                continue
                            row_day = row.get("match_date")
                            if isinstance(row_day, datetime):
                                row_day = row_day.date()
                            elif isinstance(row_day, str):
                                try:
                                    row_day = date.fromisoformat(row_day[:10])
                                except ValueError:
                                    row_day = None
                            date_fresh = locked is not None and (
                                locked[2] is None or (isinstance(row_day, date) and row_day >= locked[2])
                            )
                            if locked and date_fresh and (
                                (locked[1] == "postponed" and incoming_status in ("not_started", "in_play", "finished"))
                                or (locked[1] == "not_started" and incoming_status in ("in_play", "finished"))
                                or (locked[1] == "in_play" and incoming_status == "finished")
                            ):
                                self.conn.execute(
                                    "UPDATE core.provider_ids SET is_current=false, updated_at=now() WHERE entity_type='match' AND provider='pitchapi' AND entity_id=%s AND is_current",
                                    (mid,),
                                )
                                self.conn.execute(
                                    "UPDATE core.provider_ids SET is_current=true, updated_at=now() WHERE entity_type='match' AND provider='pitchapi' AND provider_key=%s AND entity_id=%s",
                                    (key, mid),
                                )
                                promoted_alias = True
                        if not promoted_alias:
                            self._cache_set("resolve", ("match", key), mid)
                            self._cache_set("key_current", ("match", key), False)
                            ids_out[orig_idx] = mid
                            continue
                    self._cache_set("resolve", ("match", key), mid)
                    self._cache_set("key_current", ("match", key), True)
                else:
                    mid = None
                linked_opta_match = False
                if mid is None:
                    sheet = None
                    if reviewed:
                        sheet, conflicts = reviewed.find(
                            competition_season_id, row.get("match_date"), row.get("home_team_id"),
                            row.get("away_team_id"), row.get("status"), row.get("home_score"), row.get("away_score"))
                        if conflicts or (sheet and not reviewed.permits(self.conn, "pitchapi", key, sheet)):
                            raise StoreError("MATCH_KEY_CONFLICT")
                    if not sheet and key in conflicts_by_key:
                        if conflicts_by_key[key]:
                            self._hold_fixture_sides(key, *conflicts_by_key[key])
                        continue
                    matched_mid = sheet or exact.get(orig_idx)
                    if matched_mid is None:
                        matched_mid = self._match_opta_only_match(competition_season_id, sid, row)
                        if matched_mid in reserved:
                            # The same calendar gives the played fixture its own exact key.
                            # An unbound cancellation cannot claim it or create a second match.
                            if row.get("status") == "canceled":
                                continue
                            matched_mid = None
                    if matched_mid is not None:
                        if reviewed and matched_mid in reviewed.ids and sheet is None:
                            raise StoreError("MATCH_KEY_CONFLICT")
                        if can_relock and matched_mid not in locked_mids:
                            raise _RelockMatches(locked_mids | {matched_mid})
                        # Lock the candidate Opta match and atomically claim its PitchAPI slot so concurrent keys cannot collide.
                        locked = self.conn.execute(
                            """SELECT status::text, home_score, away_score, home_score_ht, away_score_ht,
                                      home_score_90, away_score_90, home_score_et, away_score_et,
                                      home_penalty_score, away_penalty_score, match_date FROM core.matches WHERE id=%s FOR UPDATE""",
                            (matched_mid,),
                        ).fetchone()
                        locked_mids.add(matched_mid)
                        if locked:
                            locked, match_day = locked[:-1], locked[-1]
                            if obsolete_cancellation(row.get("status"), cancellation_day(row), locked[0], match_day):
                                continue
                        active = self.conn.execute(
                            """SELECT bool_or(is_current) FROM core.provider_ids
                               WHERE entity_type='match' AND provider='pitchapi' AND entity_id=%s""",
                            (matched_mid,),
                        ).fetchone()[0]
                        confirmed = (not sheet and locked and orig_idx in exact and active is None
                                     and locked[0] == row.get("status") == "finished"
                                     and _confirmed_extra_time(row, locked[1:]))
                        if (not sheet and locked and locked[0] in ("finished", "awarded") and not confirmed
                                and any(row.get(c) is not None for c in SCORE_FIELDS[4:])
                                and (row.get("status") != "finished" or _periods_conflict(row, locked[1:]))):
                            self._hold_fixture_sides(key, row, [matched_mid])
                            continue
                        if not sheet and locked and orig_idx in exact:
                            final = row.get("home_score"), row.get("away_score")
                            different = None not in (*final, *locked[1:3]) and final != locked[1:3]
                            if locked[0] != "finished" or active is False or (different and not confirmed):
                                self._hold_fixture_sides(key, row, [matched_mid])
                                continue
                        if sheet and active:
                            # A new key for the exact result only adds an alias. Keep the
                            # first active link, including the public URL of a corrected fixture.
                            if not self.conn.execute(
                                """INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                                   VALUES('match','pitchapi',%s,%s,false) ON CONFLICT DO NOTHING RETURNING entity_id""",
                                (key, sheet),
                            ).fetchone():
                                raise StoreError("MATCH_KEY_CONFLICT")
                            self._cache_set("resolve", ("match", key), sheet)
                            self._cache_set("key_current", ("match", key), False)
                            ids_out[orig_idx] = sheet
                            continue
                        if locked and active is None:
                            claimed = self.conn.execute(
                                "INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES('match','pitchapi',%s,%s) ON CONFLICT DO NOTHING RETURNING entity_id",
                                (key, matched_mid),
                            ).fetchone()
                            if claimed:
                                mid = matched_mid
                                linked_opta_match = True
                                self._cache_set("resolve", ("match", key), mid)
                                self._cache_set("key_current", ("match", key), True)
                                if not sheet:
                                    self._cache_set("opta", ("match", mid), True)
                        if sheet and mid is None:
                            raise StoreError("MATCH_KEY_CONFLICT")
                if mid is None:
                    pa_match = self._match_existing_pitchapi_match(competition_season_id, sid, row)
                    if pa_match is not None:
                        matched_mid, existing_status = pa_match
                        if reviewed and matched_mid in reviewed.ids:
                            raise StoreError("MATCH_KEY_CONFLICT")
                        if can_relock and matched_mid not in locked_mids:
                            raise _RelockMatches(locked_mids | {matched_mid})
                        # Lock parent match row first (honoring 151_snapshot_match_ownership.sql).
                        locked = self.conn.execute(
                            "SELECT id, status::text, match_date FROM core.matches WHERE id=%s FOR UPDATE",
                            (matched_mid,),
                        ).fetchone()
                        locked_mids.add(matched_mid)
                        if locked:
                            cur_status = locked[1]
                            incoming_status = row.get("status")
                            if obsolete_cancellation(incoming_status, cancellation_day(row), cur_status, locked[2]):
                                continue
                            row_day = row.get("match_date")
                            if isinstance(row_day, datetime):
                                row_day = row_day.date()
                            elif isinstance(row_day, str):
                                try:
                                    row_day = date.fromisoformat(row_day[:10])
                                except ValueError:
                                    row_day = None
                            date_fresh = locked[2] is None or (isinstance(row_day, date) and row_day >= locked[2])
                            should_promote = date_fresh and (
                                (cur_status == "postponed" and incoming_status in ("not_started", "in_play", "finished"))
                                or (cur_status == "not_started" and incoming_status in ("in_play", "finished"))
                                or (cur_status == "in_play" and incoming_status == "finished")
                            )
                            if should_promote:
                                # Separate statements honor partial unique index provider_ids_current (008).
                                self.conn.execute(
                                    "UPDATE core.provider_ids SET is_current=false, updated_at=now() WHERE entity_type='match' AND provider='pitchapi' AND entity_id=%s AND is_current",
                                    (matched_mid,),
                                )
                                claimed = self.conn.execute(
                                    "INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current) VALUES('match','pitchapi',%s,%s,true) ON CONFLICT DO NOTHING RETURNING entity_id",
                                    (key, matched_mid),
                                ).fetchone()
                                if not claimed:
                                    raise StoreError("MATCH_KEY_CONFLICT")
                                mid = matched_mid
                                self._cache_set("resolve", ("match", key), mid)
                                self._cache_set("key_current", ("match", key), True)
                            else:
                                # Keep existing current key sticky; attach duplicate key as non-current alias (resolves, never overwrites).
                                self.conn.execute(
                                    "INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current) VALUES('match','pitchapi',%s,%s,false) ON CONFLICT DO NOTHING",
                                    (key, matched_mid),
                                )
                                self._cache_set("resolve", ("match", key), matched_mid)
                                self._cache_set("key_current", ("match", key), False)
                                ids_out[orig_idx] = matched_mid
                                continue
                changed = calculated = True
                old_scopes = set()
                moved = False
                live_status = None
                current = None
                if mid:
                    current = self.conn.execute(
                        """SELECT competition_season_id,season_id,home_team_id,away_team_id,source::text,match_date,status::text,first_finished_at,
                                  home_score,away_score,home_score_ht,away_score_ht,home_score_90,away_score_90,
                                  home_score_et,away_score_et,home_penalty_score,away_penalty_score,
                                  (kickoff_at AT TIME ZONE 'UTC')::date
                           FROM core.matches WHERE id=%s FOR UPDATE""",
                        (mid,),
                    ).fetchone()
                    current, kickoff_day = current[:-1], current[-1]
                    live_date, live_status = current[5], current[6]
                    incoming_day = row.get("match_date")
                    if isinstance(incoming_day, datetime):
                        incoming_day = incoming_day.date()
                    elif isinstance(incoming_day, str):
                        try:
                            incoming_day = date.fromisoformat(incoming_day[:10])
                        except ValueError:
                            incoming_day = None
                    incoming_status = row.get("status")
                    if obsolete_cancellation(incoming_status, cancellation_day(row), live_status, live_date or kickoff_day):
                        ids_out[orig_idx] = mid
                        continue
                    if (incoming_status == "finished" and live_status not in COUNTED_STATUSES
                            and row.get("home_score") is None):
                        # Do not freeze a provisional total as the final result.
                        ids_out[orig_idx] = mid
                        continue
                    # The reviewed sheet owns the fixture and its scores until that decision is retired.
                    # A later calendar may supply other details, but a completed stale result is still stale.
                    if current[4] == "vega" and live_status in ("finished", "awarded") and (decided := self.conn.execute(
                        """SELECT m.home_score,m.away_score,m.has_playoff FROM core.provider_ids p JOIN core.matches m ON m.id=p.entity_id
                           WHERE p.entity_type='match' AND p.provider='vega' AND p.entity_id=%s
                             AND p.is_current AND p.provider_key LIKE 'league-sheet:%%'""", (mid,)
                    ).fetchone()):
                        if (incoming_status != live_status or (row.get("home_score"), row.get("away_score")) != decided[:2]
                                or current[:4] != (competition_season_id, sid, row.get("home_team_id"), row.get("away_team_id"))
                                or incoming_day is not None and incoming_day != live_date):
                            ids_out[orig_idx] = mid
                            continue
                        for column in ("source", "status", "kickoff_at", "match_date", "home_score", "away_score",
                                       "home_score_ht", "away_score_ht", "home_score_90", "away_score_90",
                                       "home_score_et", "away_score_et", "home_penalty_score", "away_penalty_score"):
                            row.pop(column, None)
                        # A missing regular matchday can be supplied later, but a
                        # provider's "Final" must never take a league win out of the table.
                        playoff = row.pop("has_playoff", None)
                        row.pop("leg", None)
                        if (decided[2] or playoff or not row.get("round_id") or not self.conn.execute(
                                """SELECT 1 FROM core.rounds WHERE id=%s AND competition_season_id=%s
                                     AND stage='regular' AND name ~ '^[0-9]+$'""",
                                (row["round_id"], competition_season_id)).fetchone()):
                            row.pop("round_id", None)
                    # PN-56j / PN-56p: Reject stale earlier-dated or undated in_play/finished rewind over a dated
                    # postponed match, while permitting an explicit earlier-dated not_started reschedule (Fable R3 P2).
                    if (
                        live_status == "postponed"
                        and live_date is not None
                        and incoming_status in ("in_play", "finished")
                        and (
                            incoming_day is None
                            or (isinstance(incoming_day, date) and incoming_day < live_date)
                        )
                    ):
                        ids_out[orig_idx] = mid
                        continue
                    old_scopes = {(None, current[2]), (None, current[3])}
                    # A phase whose pair another source's observation governs (core.match_score_selections, 186;
                    # backend/panna/FAILURE_MODES.md section 8): its two cells are not this writer's to write, nor to
                    # compare. Read under the match's lock, which the publication takes too.
                    governed = set()
                    for (phase,) in self.conn.execute(
                        "SELECT score_phase FROM core.match_score_selections WHERE match_id=%s", (mid,)
                    ).fetchall():
                        for column in GOVERNED_CELLS.get(phase, ()):
                            governed.add(column)
                            row.pop(column, None)
                    # The provider sends no shoot-out score: its blank erases none (backend/vega/panna/FAILURE_MODES.md, PN-192).
                    for column in ("home_penalty_score", "away_penalty_score"):
                        if column in row and row[column] is None:
                            del row[column]
                    # PN-06 + PN-81 (OP-04): Separate fixture lifecycle transitions & post-ET phases from
                    # final historical authority so Opta ownership NEVER freezes unplayed fixtures!
                    owned = current[4] == "opta" or self._family_owned_by_opta(mid, "summary")
                    crossed = None not in current[2:4] and (
                        row.get("home_team_id") == current[3] or row.get("away_team_id") == current[2])
                    if crossed and (owned or self._is_opta_entity("match", mid)):
                        if not owned or not self._align_opta_sides(mid, current, row, source, incoming_day):
                            self._hold_fixture_sides(key, row, [mid])
                            continue
                    elif (live_status in COUNTED_STATUSES
                          and (owned or governed or live_status == "awarded" or incoming_status != "finished"
                               or row.get("home_score") is None or any(value is not None for value in current[10:]))
                          and any(
                            old is not None and row.get(field, old) != old
                            for old, field in zip(current[2:4], ("home_team_id", "away_team_id")))):
                        self._hold_fixture_sides(key, row, [mid])
                        continue
                    first_final = incoming_status in COUNTED_STATUSES and live_status not in COUNTED_STATUSES
                    if first_final:
                        _terminal_periods(row, current[8:])
                    if live_status in ("finished", "awarded"):
                        if owned and (live_status == "awarded" or incoming_status not in (None, "finished")):
                            for field in SCORE_FIELDS:
                                row.pop(field, None)
                        elif not owned and current[4] == "pitchapi":
                            if incoming_status == "awarded" and row.get("home_score") is not None:
                                _terminal_periods(row, current[8:])
                            elif (live_status == "awarded" or incoming_status in (
                                    "in_play", "not_started", "postponed", "suspended", "awarded")):
                                if governed or not _pitch_restart(row, current, incoming_day):
                                    ids_out[orig_idx] = mid
                                    continue
                                if incoming_status == "not_started":
                                    # A later kickoff withdraws the whole played result,
                                    # even when the new schedule omits its score fields.
                                    row.update(dict.fromkeys(SCORE_FIELDS[:4]))
                            elif incoming_status in (None, "finished"):
                                _keep_pitch_periods(row, current[8:])
                            elif any(value is not None for value in current[12:]):
                                ids_out[orig_idx] = mid
                                continue
                    for field in governed:
                        row.pop(field, None)
                    if owned:
                        row.pop("source", None)
                        # The verified absence of a decider is not a blank for a stale report to fill.
                        # Keep the normal provider rules for metadata and for every other match.
                        if (live_status == "finished" and incoming_status in (None, "finished")
                                and all(v is None for v in current[14:18])
                                and any(row.get(k) is not None for k in SCORE_FIELDS[6:])):
                            from .panna.reviewed_results import confirmed_interruption

                            if confirmed_interruption(self.conn, key, mid):
                                for field in SCORE_FIELDS[6:]:
                                    row.pop(field, None)
                        allow_lifecycle_forward = (live_status, incoming_status) in _LIFECYCLE_FORWARD
                        allow_schedule_update = (live_status in ("not_started", "postponed", "suspended")) and not linked_opta_match
                        # R2-P1-1 + R4-P1-3: Never enable live score writes on postponement/suspension (NULL scores!)
                        allow_live_scores = (
                            incoming_status in ("in_play", "finished", "awarded")
                            and (allow_lifecycle_forward or live_status == "in_play")
                        )
                        allow_aet_advance = False
                        if (
                            live_status == "finished"
                            and incoming_status in (None, "finished")
                            and any(row.get(k) is not None for k in SCORE_FIELDS[2:])
                        ):
                            ex_scores = current[8:]
                            partial = any((source.get(f"home_{p}") is None) != (source.get(f"away_{p}") is None)
                                          for p in ("score_90", "score_et"))
                            if partial:
                                for field in SCORE_FIELDS:
                                    row.pop(field, None)
                            else:
                                ex_hs, ex_as, ex_hht, ex_aht, ex_h90, ex_a90, ex_het, ex_aet, ex_hpen, ex_apen = ex_scores
                                from .panna.reconcile import _aet_scores_compatible

                                decider = row.get("home_score_et") is not None or row.get("home_penalty_score") is not None
                                allow_aet_advance = decider and _aet_scores_compatible(
                                    row.get("home_score"), row.get("away_score"),
                                    ex_hs, ex_as,
                                    pa_hht=row.get("home_score_ht"), pa_aht=row.get("away_score_ht"),
                                    opta_hht=ex_hht, opta_aht=ex_aht,
                                    pa_h90=row.get("home_score_90"), pa_a90=row.get("away_score_90"),
                                    opta_h90=ex_h90, opta_a90=ex_a90,
                                    pa_het=row.get("home_score_et"), pa_aet=row.get("away_score_et"),
                                    opta_het=ex_het, opta_aet=ex_aet,
                                    pa_hpen=row.get("home_penalty_score"), pa_apen=row.get("away_penalty_score"),
                                    opta_hpen=ex_hpen, opta_apen=ex_apen,
                                )
                                if not allow_aet_advance and _periods_conflict(row, ex_scores):
                                    if crossed:
                                        self._hold_fixture_sides(key, row, [mid])
                                        continue
                                    for phase in SCORE_PHASES:
                                        row.pop(f"home_{phase}", None)
                                        row.pop(f"away_{phase}", None)
                                else:
                                    # Only a plain Opta result observed before the first
                                    # decider can be the baseline. Never splice two feeds.
                                    # When the second feed reports the same complete score,
                                    # a later partial event import cannot withdraw that result.
                                    reported = tuple(row.get(k) for k in SCORE_FIELDS[:2] + SCORE_FIELDS[4:8])
                                    if (incoming_status == "finished" and None not in reported
                                            and reported == ex_scores[:2] + ex_scores[4:8]):
                                        row["computed_extra_time"] = None
                                    first_kicks = (
                                        None not in (ex_hs, ex_as)
                                        and (row.get("home_score"), row.get("away_score")) == (ex_hs, ex_as)
                                        and all(v is None for v in (ex_het, ex_aet, ex_hpen, ex_apen,
                                                                     row.get("home_score_et"), row.get("away_score_et")))
                                        and row.get("home_penalty_score") is not None and row.get("away_penalty_score") is not None
                                    )
                                    if ((allow_aet_advance or first_kicks) and ex_h90 is None and ex_a90 is None
                                            and row.get("home_score_90") is None and row.get("away_score_90") is None):
                                        row["home_score_90"], row["away_score_90"] = ex_hs, ex_as
                        opta_cols = [c for c in OPTA_MATCH_CELLS if c != "source" and c in row]
                        if opta_cols:
                            existing = self.conn.execute(
                                sql.SQL("SELECT {} FROM core.matches WHERE id=%s").format(
                                    sql.SQL(",").join(map(sql.Identifier, opta_cols))
                                ),
                                (mid,),
                            ).fetchone()
                            if crossed and not allow_live_scores and any(
                                c.endswith(("score", "score_ht", "score_90", "score_et"))
                                and val is not None and row[c] is not None and row[c] != val
                                and not (allow_aet_advance and c in ("home_score", "away_score"))
                                for c, val in zip(opta_cols, existing)
                            ):
                                self._hold_fixture_sides(key, row, [mid])
                                continue
                            for c, val in zip(opta_cols, existing):
                                if val is not None:
                                    if c == "status" and allow_lifecycle_forward:
                                        continue
                                    if c in ("match_date", "kickoff_at") and allow_schedule_update:
                                        continue
                                    if c in SCORE_FIELDS[4:] and allow_live_scores:
                                        # These cells were provisional until the first final report.
                                        if first_final or row[c] is not None:
                                            continue
                                    if c in SCORE_FIELDS[2:4] and first_final and incoming_status == "awarded":
                                        continue
                                    if c in ("home_score", "away_score", "home_score_ht", "away_score_ht") and allow_live_scores and row.get(c) is not None:
                                        continue
                                    if c in ("home_score", "away_score") and allow_aet_advance and row.get(c) is not None:
                                        continue
                                    row.pop(c, None)
                    moved = current[:2] != (competition_season_id, sid)
                    if moved:
                        # The provider names another edition (or /date had none and the
                        # current one was assumed): move the match while it has no
                        # after-match facts; otherwise refuse, visibly.
                        self._move(mid, current[0], current[1], competition_season_id, sid)
                        self._dirty(mid, current[0], old_scopes)
                    cols = list(row)
                    if cols:
                        old = self.conn.execute(
                            sql.SQL("SELECT {} FROM core.matches WHERE id=%s").format(
                                sql.SQL(",").join(map(sql.Identifier, cols))
                            ),
                            (mid,),
                        ).fetchone()
                        changed = linked_opta_match or moved or tuple(row.values()) != old
                        calculated = linked_opta_match or moved or any(
                            value != before and cell not in UNCALCULATED_CELLS
                            for (cell, value), before in zip(row.items(), old)
                        )
                    else:
                        changed = calculated = linked_opta_match or moved
                    if changed and cols:
                        self.conn.execute(
                            sql.SQL(
                                "UPDATE core.matches SET {},revision=revision+1,updated_at=now() WHERE id=%s"
                            ).format(
                                sql.SQL(",").join(
                                    sql.SQL("{}=%s").format(sql.Identifier(k))
                                    for k in row
                                )
                            ),
                            [*row.values(), mid],
                        )
                    if (
                        changed
                        and not linked_opta_match
                        and (
                            moved
                            or live_date != incoming_day
                            or current[2] != row.get("home_team_id")
                            or current[3] != row.get("away_team_id")
                        )
                    ):
                        collision_checks.append((mid, key))
                        for tid in (row.get("home_team_id"), row.get("away_team_id")):
                            if tid:
                                split_check_teams.add(int(tid))
                else:
                    if row.get("status") in COUNTED_STATUSES:
                        _terminal_periods(row)
                    cols = list(row)
                    mid = self.conn.execute(
                        sql.SQL(
                            "INSERT INTO core.matches ({}) VALUES ({}) RETURNING id"
                        ).format(
                            sql.SQL(",").join(map(sql.Identifier, cols)),
                            sql.SQL(",").join(sql.Placeholder() for _ in cols),
                        ),
                        list(row.values()),
                    ).fetchone()[0]
                    self.conn.execute(
                        "INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES('match','pitchapi',%s,%s)",
                        (key, mid),
                    )
                    self._cache_set("resolve", ("match", key), mid)
                    self._cache_set("key_current", ("match", key), True)
                    for tid in (row.get("home_team_id"), row.get("away_team_id")):
                        if tid:
                            split_check_teams.add(int(tid))
                # The locked row already tells us whether this result has a first whistle.
                if row.get("status") == "finished" and (current is None or row.get("first_finished_at", current[7]) is None):
                    self.conn.execute(
                        "UPDATE core.matches SET first_finished_at=COALESCE(first_finished_at,now()) WHERE id=%s",
                        (mid,),
                    )
                self.conn.execute(
                    "INSERT INTO core.match_coverage(season_id,match_id) VALUES(%s,%s) ON CONFLICT DO NOTHING",
                    (sid, mid),
                )
                for tid in (row.get("home_team_id"), row.get("away_team_id")):
                    if tid:
                        ins_ts = self.conn.execute(
                            "INSERT INTO core.team_seasons(team_id,competition_season_id) VALUES(%s,%s) ON CONFLICT DO NOTHING RETURNING team_id",
                            (tid, competition_season_id),
                        ).fetchone()
                        if ins_ts:
                            split_check_teams.add(int(tid))
                if changed:
                    effective_status = row.get("status") if row.get("status") is not None else live_status
                    match_teams = old_scopes | {
                        (None, row.get("home_team_id")),
                        (None, row.get("away_team_id")),
                    }
                    # Only enqueue finished/awarded-match aggregate recalculations in ops.dirty_scopes.
                    # Reschedules, postponements, and live in_play score updates still bump versions &
                    # ops.dirty_editions immediately without triggering full-edition aggregate rebuilds, as does
                    # an attendance, a venue or a referee filled in after the match (UNCALCULATED_CELLS).
                    if calculated and (
                        moved
                        or linked_opta_match
                        or live_status in ("finished", "awarded")
                        or effective_status in ("finished", "awarded")
                    ):
                        # A match that ends for the first time, in its own edition and between its two clubs, counted for
                        # nothing until now: it moves these clubs, its players and the table, which the calculator writes
                        # on their pass. Anything else (a corrected score, a result taken back, another club or edition,
                        # a match first seen finished) recalculates the edition whole.
                        whistle = (
                            current is not None
                            and not moved
                            and not linked_opta_match
                            and row.get("status") == "finished"
                            and live_status not in ("finished", "awarded")
                            and current[7] is None
                            and current[2] is not None
                            and current[3] is not None
                            and (row.get("home_team_id", current[2]), row.get("away_team_id", current[3])) == current[2:4]
                            and self._own_edition(competition_season_id)
                        )
                        if whistle:
                            match_teams |= self._scopes(mid, PLAYED, season_id=sid)
                        self._dirty(mid, competition_season_id, match_teams, edition_wide=not whistle)
                    else:
                        self._bump("match", mid)
                        self._bump("competition_season", competition_season_id)
                        self._bump("home", 1)
                        for _, tid in match_teams:
                            if tid:
                                self._bump("team", tid)
                if family == "summary":
                    fingerprint = digest(
                        NormalizedFamily(rows={"core.matches": [source]})
                    )
                    self.conn.execute(
                        "INSERT INTO ops.family_state(match_id,family,fingerprint,status,last_success_at,last_attempt_at) VALUES(%s,'summary',%s,'ok',now(),now()) ON CONFLICT(match_id,family) DO UPDATE SET fingerprint=EXCLUDED.fingerprint,status='ok',last_success_at=now(),last_attempt_at=now(),updated_at=now()",
                        (mid, fingerprint),
                    )
                ids_out[orig_idx] = mid
            for c_mid, c_key in collision_checks:
                self._flag_cross_provider_match_collision(c_mid, competition_season_id, sid, c_key)
            if split_check_teams:
                self._flag_same_provider_team_split(competition_season_id, sid, split_check_teams)
            self._flush_dirty_scopes()
            self._flush_versions()
            if self._has_ml_observations and ids_out:
                # Read effective rows (after ownership and alias arbitration) once
                # per page. An unchanged replay can also fill a missing baseline.
                mids = sorted({mid for mid in ids_out if mid is not None})
                size = ml_observations.SCHEDULE_BATCH_LIMIT
                received_at = getattr(batch, "collector_received_at", None)
                with self._observation_savepoint(family):
                    for start in range(0, len(mids), size):
                        ml_observations.capture_schedule_batch(
                            self.conn, match_ids=mids[start:start + size], received_at=received_at)
            return ids_out

    PRE_MATCH_FAMILIES = ("lineups", "h2h")

    def _move(self, mid, old_edition, old_season, edition, season):
        """Move a match to another edition; its detail rows live in the season's partition."""
        if self.conn.execute(
            """SELECT 1 FROM ops.family_state WHERE match_id=%s AND family <> 'summary'
               AND NOT (family = ANY(%s))
               AND (status IN ('ok','unavailable') OR last_success_at IS NOT NULL)""",
            (mid, list(self.PRE_MATCH_FAMILIES)),
        ).fetchone():
            raise StoreError("MATCH_SEASON_CHANGED")
        # Forecast lineups and h2h are fetched again after the final whistle.
        for family in self.PRE_MATCH_FAMILIES:
            for table in FAMILY_TABLES[family]:
                self.conn.execute(
                    sql.SQL("DELETE FROM core.{} WHERE match_id=%s AND season_id=%s").format(sql.Identifier(table)),
                    (mid, old_season),
                )
        self.conn.execute(
            "DELETE FROM ops.family_state WHERE match_id=%s AND family = ANY(%s)",
            (mid, list(self.PRE_MATCH_FAMILIES)),
        )
        self.conn.execute(
            "DELETE FROM core.match_coverage WHERE match_id=%s AND season_id=%s", (mid, old_season)
        )
        round_name = self.conn.execute(
            "SELECT r.name FROM core.matches m JOIN core.rounds r ON r.id = m.round_id WHERE m.id=%s", (mid,)
        ).fetchone()
        self.conn.execute(
            "UPDATE core.matches SET competition_season_id=%s, season_id=%s, round_id=%s, revision=revision+1, updated_at=now() WHERE id=%s",
            (edition, season, self.round(edition, round_name[0]) if round_name else None, mid),
        )
        self.conn.execute(
            "INSERT INTO core.match_coverage(season_id,match_id) VALUES(%s,%s) ON CONFLICT DO NOTHING",
            (season, mid),
        )

    def _only_shot_names(self, sid, mid, batch, prior):
        """Under the match lock, prove the previous receipt differs only in its unlinked names."""
        rows = batch.rows.get("core.shots")
        if not rows or not any(r.get("player_id") is None for r in rows):
            return False
        stored = {no: (key, name, pid) for no, key, name, pid in self.conn.execute(
            """SELECT shot_no,provider_shot_key,reported_player_name,player_id FROM core.shots
               WHERE season_id=%s AND match_id=%s AND reviewed_scorer IS NULL""", (sid, mid))}
        if len(stored) != len(rows):
            return False
        previous, renamed = [], []
        for r in rows:
            no = r["shot_no"]
            if no not in stored or stored[no][0] != r.get("provider_shot_key"):
                return False
            _, old, player = stored.pop(no)
            row = dict(r)
            name = row.pop("reported_player_name", None)
            if name != old:
                if player is not None or r.get("player_id") is not None:
                    return False
                renamed.append((no, name))
            if old:
                row["reported_player_name"] = old
            previous.append(row)
        if not renamed or digest(NormalizedFamily(rows={"core.shots": previous})) != prior:
            return False
        self.conn.execute(
            """UPDATE core.shots s SET reported_player_name=n.name, updated_at=now()
               FROM unnest(%s::smallint[],%s::text[]) n(no,name)
               WHERE s.season_id=%s AND s.match_id=%s AND s.shot_no=n.no AND s.player_id IS NULL""",
            (*map(list, zip(*renamed)), sid, mid))
        return True

    def _keeps_reviewed_goals(self, sid, mid, batch):
        """Only a complete, attributed sequence may take over a published league sheet.

        Check the persistent result key even after PitchAPI takes ownership of events.
        Resolve players by their provider key. A printed name can veto a different
        scorer on the first transfer, but can never create a player link.
        """
        stored = self.conn.execute(
            """SELECT e.team_id,e.minute,coalesce(e.minute_added,0),e.period::text,
                      e.score_home,e.score_away,coalesce(e.is_own_goal,false),coalesce(e.is_penalty,false),
                      e.player_id,e.player_name
               FROM core.match_events e
               WHERE e.season_id=%s AND e.match_id=%s AND e.event_type='goal'
                 AND EXISTS (SELECT 1 FROM core.provider_ids p WHERE p.entity_type='match'
                             AND p.entity_id=e.match_id AND p.provider='vega' AND p.is_current
                             AND p.provider_key LIKE 'league-sheet:%%')
               ORDER BY e.seq""", (sid, mid)).fetchall()
        if not stored:
            return True
        goals = [self._row(r) for r in batch.rows.get("core.match_events", ()) if r["event_type"] == "goal"]
        if batch.coverage != "ok" or len(goals) != len(stored) or any(r["player_id"] is None for r in goals):
            return False
        names = dict(self.conn.execute("SELECT id,name FROM core.players WHERE id=ANY(%s)",
                                      (sorted({r["player_id"] for r in goals}),)).fetchall())
        for r, old in zip(goals, stored):
            facts = (r["team_id"], r.get("minute"), r.get("minute_added") or 0, r.get("period"),
                     r.get("score_home"), r.get("score_away"), bool(r.get("is_own_goal")), bool(r.get("is_penalty")))
            name = (names.get(r["player_id"]) or "").strip()
            if facts != old[:8] or not name:
                return False
            if old[8] is not None:
                if r["player_id"] != old[8]:
                    return False
            elif name.casefold() != (old[9] or "").strip().casefold():
                return False
        return True

    def _partial_after_merge(self, sid, mid, family, batch, last_success):
        """A current key alone cannot withdraw the other feed's observations."""
        if family not in ("lineups", "player_stats", "events", "shots") or "match_redirects" not in self.columns:
            return False
        score = self.conn.execute(
            """SELECT m.home_score + m.away_score, max(r.merged_at)
               FROM core.matches m
               JOIN core.provider_ids p ON p.entity_type='match' AND p.provider='opta'
                    AND p.entity_id=m.id AND p.is_current
               JOIN core.match_redirects r ON r.match_id=m.id
               WHERE m.id=%s GROUP BY m.id""",
            (mid,),
        ).fetchone()
        if not score:
            return False
        # A complete response after the latest merge restores the provider's
        # ability to withdraw entries. The published score still governs goals.
        verified = last_success is not None and last_success > score[1]
        for table in FAMILY_TABLES[family]:
            incoming = batch.rows.get("core." + table, ())
            kind = {"match_events": "event_type", "shots": "outcome"}.get(table)
            goals = sql.SQL("count(*) FILTER (WHERE {}='goal' AND period IS DISTINCT FROM 'penalties')").format(
                sql.Identifier(kind)
            ) if kind else sql.SQL("0")
            count, scored = self.conn.execute(
                sql.SQL("SELECT count(*), {} FROM core.{} WHERE season_id=%s AND match_id=%s").format(
                    goals, sql.Identifier(table)),
                (sid, mid),
            ).fetchone()
            if len(incoming) < count and not verified:
                return True
            if kind and scored:
                supplied = sum(r.get(kind) == "goal" and r.get("period") != "penalties" for r in incoming)
                if supplied < scored and supplied != score[0]:
                    return True
        return False

    def save_family(self, mid, family, batch, *, lease=None, provider_key=None):
        if family not in FAMILY_TABLES or batch.coverage not in ("ok", "unavailable"):
            raise StoreError("INVALID_FAMILY")
        # Direct Store callers can supply a normalized batch without transport
        # metadata. In that case the first known receipt is this handoff.
        if family == "lineups" and self._has_ml_observations:
            receipt = getattr(batch, "collector_received_at", None) or datetime.now(timezone.utc)
        tables = FAMILY_TABLES[family]
        if set(batch.rows) - {"core." + t for t in tables}:
            raise StoreError("UNEXPECTED_FAMILY_TABLE")
        with self.conn.transaction(), self._tx_cache():
            self._versions.clear()
            self._dirty_queue.clear()
            if lease:
                job_id, token = lease
                if not self.conn.execute(
                    "SELECT id FROM ops.fetch_jobs WHERE id=%s AND lease_token=%s AND state='leased' AND lease_until>clock_timestamp() AND family=%s AND entity_type='match' AND entity_id=%s FOR UPDATE",
                    (job_id, token, family, mid),
                ).fetchone():
                    raise StoreError("LEASE_LOST")
            # PN-07: Opta owns this family on this match -> keep Opta's rows intact and ack the lease cleanly.
            if self._family_owned_by_opta(mid, family):
                if lease:
                    from .jobs import ack

                    ack(self.conn, *lease)
                return False
            key_row = self.conn.execute(
                "SELECT provider_key FROM core.provider_ids WHERE entity_type='match' AND provider='pitchapi' AND entity_id=%s AND is_current",
                (mid,),
            ).fetchone()
            if key_row is None or (provider_key is not None and key_row[0] != provider_key):
                if lease:
                    from .jobs import ack

                    ack(self.conn, *lease)
                return False
            key = key_row[0]
            self.conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                ("pitchapi:match:" + key,),
            )
            match_row = self.conn.execute(
                """SELECT season_id,competition_season_id,home_team_id,away_team_id,status::text,source::text
                   FROM core.matches WHERE id=%s FOR UPDATE""",
                (mid,),
            ).fetchone()
            if match_row is None:
                if lease:
                    from .jobs import ack

                    ack(self.conn, *lease)
                return False
            sid, eid, home, away, status, source = match_row
            # PN-52: Re-verify BOTH Opta family ownership AND current PitchAPI key UNDER the parent match lock
            # (handles concurrent Opta takeover and key demotion even when provider_key was not passed explicitly).
            for frame in self._cache_stack:
                frame["opta"].pop(("family", mid, family), None)
            if self._family_owned_by_opta(mid, family):
                if lease:
                    from .jobs import ack

                    ack(self.conn, *lease)
                return False
            expected_key = provider_key if provider_key is not None else key
            live_key = self.conn.execute(
                "SELECT provider_key FROM core.provider_ids WHERE entity_type='match' AND provider='pitchapi' AND entity_id=%s AND is_current",
                (mid,),
            ).fetchone()
            if live_key is None or live_key[0] != expected_key:
                if lease:
                    from .jobs import ack

                    ack(self.conn, *lease)
                return False
            if status == "finished" and not any(batch.rows.values()) and any(
                self.conn.execute(
                    sql.SQL("SELECT EXISTS (SELECT 1 FROM core.{} WHERE season_id=%s AND match_id=%s)").format(sql.Identifier(table)),
                    (sid, mid),
                ).fetchone()[0]
                for table in tables
            ):
                # A finished match's family answered without a row (an empty list, or unavailable) while it holds the
                # rows of an accepted answer: refused, the rows kept; the failure path makes the family due again
                # (FAILURE_MODES.md §37, E02d). A first empty answer is written as before.
                raise StoreError("EMPTY_AFTER_OBSERVATION")
            self.references(batch)
            self._unknown(family, batch)
            fingerprint = digest(batch)
            prior = self.conn.execute(
                "SELECT fingerprint,status,last_success_at FROM ops.family_state WHERE match_id=%s AND family=%s",
                (mid, family),
            ).fetchone()
            prior_prov = None
            if self._has_provenance:
                prov_row = self.conn.execute(
                    "SELECT provider::text FROM ops.family_provenance WHERE match_id=%s AND family=%s",
                    (mid, family),
                ).fetchone()
                prior_prov = prov_row[0] if prov_row else None
            if status in ("finished", "awarded"):
                success = prior[2] if prior_prov == "pitchapi" and prior and prior[0] is not None else None
                if self._partial_after_merge(sid, mid, family, batch, success):
                    raise StoreError("PARTIAL_AFTER_MERGE")
            # PN-83 / P1-11 + P0-9: Force rewrite on PitchAPI rollback after an Opta takeover (`prior_prov == 'opta'`
            # or NULL fingerprint cleared by `_mark_family_opta`), while keeping unchanged pre-Panna NULL-provenance
            # replays non-destructive (`changed = False`, protecting `protect_attested_archive_goals`!).
            changed = (
                not prior
                or prior[0] is None
                or bytes(prior[0]) != fingerprint
                or (self._has_provenance and batch.coverage == "ok" and prior_prov == "opta")
                or (family == "events" and prior_prov == "vega")
            )
            if (changed and family == "events" and source == "vega"
                    and not self._keeps_reviewed_goals(sid, mid, batch)):
                raise StoreError("PARTIAL_AFTER_REVIEW")
            if (changed and family == "shots" and prior_prov == "pitchapi" and batch.coverage == "ok"
                    and prior and prior[0] is not None and prior[1] == "ok"
                    and self._only_shot_names(sid, mid, batch, bytes(prior[0]))):
                self.conn.execute("UPDATE core.matches SET revision=revision+1,updated_at=now() WHERE id=%s", (mid,))
                self._bump("match", mid)
            elif changed:
                scopes = self._scopes(mid, tables, season_id=sid) | {(None, home), (None, away)}
                details = joined_details.previous(self.conn, tables[0], [(sid, mid)]) if len(tables) == 1 else {}
                for table in reversed(tables):
                    self.conn.execute(
                        sql.SQL(
                            "DELETE FROM core.{} WHERE season_id=%s AND match_id=%s"
                        ).format(sql.Identifier(table)),
                        (sid, mid),
                    )
                for table in tables:
                    grouped = {}
                    prepared = []
                    for item in batch.rows.get("core." + table, []):
                        row = self._row(item)
                        row.update(season_id=sid, match_id=mid)
                        if set(row) - self.columns[table]:
                            raise StoreError("UNKNOWN_COLUMN")
                        prepared.append(row)
                    if details:
                        joined_details.enrich(self.conn, table, details, prepared)
                    for row in prepared:
                        grouped.setdefault(tuple(row), []).append(list(row.values()))
                    if grouped:
                        with self.conn.cursor() as cur:
                            for cols, param_rows in grouped.items():
                                cur.executemany(
                                    sql.SQL("INSERT INTO core.{} ({}) VALUES ({})").format(
                                        sql.Identifier(table),
                                        sql.SQL(",").join(map(sql.Identifier, cols)),
                                        sql.SQL(",").join(sql.Placeholder() for _ in cols),
                                    ),
                                    param_rows,
                                )
                self.conn.execute(
                    sql.SQL(
                        "UPDATE core.match_coverage SET {}=%s,updated_at=now() WHERE season_id=%s AND match_id=%s"
                    ).format(sql.Identifier(family)),
                    (batch.coverage, sid, mid),
                )
                self.conn.execute(
                    "UPDATE core.matches SET revision=revision+1,updated_at=now() WHERE id=%s",
                    (mid,),
                )
                # The line-ups of a match to come are read up to nine times (planner._lineups), and no figure counts them
                # before it ends: their readers are told, nothing is recalculated. The final whistle queues the clubs
                # and these players (save_matches), whatever was queued before.
                counted = family != "lineups" or status in COUNTED_STATUSES
                self._dirty(
                    mid,
                    eid,
                    scopes | self._scopes(mid, tables, season_id=sid),
                    edition_wide=False,
                    kinds=CALCULATED[family] if counted else _NONE,
                )
            self.conn.execute(
                "INSERT INTO ops.family_state(match_id,family,fingerprint,status,last_success_at,last_attempt_at) VALUES(%s,%s,%s,%s,now(),now()) ON CONFLICT(match_id,family) DO UPDATE SET fingerprint=EXCLUDED.fingerprint,status=EXCLUDED.status,last_success_at=now(),last_attempt_at=now(),updated_at=now()",
                (mid, family, fingerprint, batch.coverage),
            )
            if status == "finished":
                self._note_missing(mid, family, "unavailable" if batch.coverage != "ok" else None if any(batch.rows.values()) else "empty")
            if self._has_provenance and batch.coverage == "ok":
                self.conn.execute(
                    "INSERT INTO ops.family_provenance(match_id,family,provider,updated_at) VALUES(%s,%s,'pitchapi',now()) ON CONFLICT(match_id,family) DO UPDATE SET provider='pitchapi',updated_at=now()",
                    (mid, family),
                )
            if lease:
                from .jobs import ack

                ack(self.conn, *lease)
            self._flush_dirty_scopes()
            self._flush_versions()
            # HTTP metadata and a withdrawal may change without any core diff.
            # Resolve raw provider keys with the same transaction cache as _row.
            if self._has_ml_observations and family == "lineups":
                with self._observation_savepoint(family):
                    ml_observations.capture_match_lineup_snapshot(
                        self.conn, season_id=sid, match_id=mid, home_team_id=home, away_team_id=away,
                        batch=batch, resolve=self.resolve, received_at=receipt,
                    )
            return changed

    def _note_missing(self, mid, family, reason):
        """What a finished match still lacks after this answer, and when it is asked for again; None: it has the family."""
        from .jobs import ASK_AGAIN, ASK_AGAIN_FOR, EXPECTED_FAMILIES

        if family not in EXPECTED_FAMILIES:
            return
        if reason is None:
            self.conn.execute("DELETE FROM ops.missing_match_data WHERE match_id=%s AND family=%s", (mid, family))
            return
        self.conn.execute(
            """INSERT INTO ops.missing_match_data AS d (match_id,family,reason,requests,next_request_at)
               SELECT m.id, %(family)s, %(reason)s, 1, CASE WHEN m.kickoff_at > now() - %(for)s THEN now() + (%(waits)s::interval[])[1] END
               FROM core.matches m WHERE m.id=%(mid)s
               ON CONFLICT(match_id,family) DO UPDATE SET reason=EXCLUDED.reason, requests=d.requests+1, last_request_at=now(),
                 next_request_at=CASE WHEN EXCLUDED.next_request_at IS NOT NULL THEN now() + (%(waits)s::interval[])[d.requests+1] END""",
            {"mid": mid, "family": family, "reason": reason, "for": ASK_AGAIN_FOR, "waits": list(ASK_AGAIN)},
        )

    def record_failure(self, mid, family, code, *, lease=None):
        if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", code):
            code = "INGESTION_ERROR"
        with self.conn.transaction():
            if (
                lease
                and not self.conn.execute(
                    "SELECT id FROM ops.fetch_jobs WHERE id=%s AND lease_token=%s AND state='leased' AND lease_until>clock_timestamp() AND family=%s AND entity_type='match' AND entity_id=%s FOR UPDATE",
                    (*lease, family, mid),
                ).fetchone()
            ):
                raise StoreError("LEASE_LOST")
            self.conn.execute(
                "SELECT id FROM core.matches WHERE id=%s FOR UPDATE", (mid,)
            )
            self.conn.execute(
                "INSERT INTO ops.parse_failures(family,entity_type,entity_id,error_code,message) VALUES(%s,'match',%s,%s,%s)",
                (family, mid, code, code),
            )
            self.conn.execute(
                "INSERT INTO ops.family_state(match_id,family,status,last_attempt_at) VALUES(%s,%s,'error',now()) ON CONFLICT(match_id,family) DO UPDATE SET status='error',last_attempt_at=now(),updated_at=now()",
                (mid, family),
            )
            # An attempt failure belongs to ops; core coverage describes the last
            # committed facts. Neither successful data nor its cache version changes.
            from .jobs import EXPECTED_FAMILIES

            if family in EXPECTED_FAMILIES:
                # Missing, unless its rows are there. No date: the job has its own retries.
                self.conn.execute(
                    sql.SQL(
                        """INSERT INTO ops.missing_match_data(match_id,family,reason,requests)
                           SELECT m.id,%s,'error',0 FROM core.matches m
                           LEFT JOIN core.match_coverage c ON c.season_id=m.season_id AND c.match_id=m.id
                           WHERE m.id=%s AND m.status='finished' AND c.{} IS DISTINCT FROM 'ok' ON CONFLICT DO NOTHING"""
                    ).format(sql.Identifier(family)),
                    (family, mid),
                )

    def log_attempt(
        self,
        family,
        event,
        *,
        entity_type=None,
        entity_id=None,
        competition_season_id=None,
        target_date=None,
        global_key=None,
    ):
        at = event["fetched_at"]
        month = (
            (at.astimezone(timezone.utc) if at.tzinfo else at).strftime("%Y%m")
            if isinstance(at, datetime)
            else None
        )
        insert_sql = (
            "INSERT INTO ops.fetch_log(family,entity_type,entity_id,competition_season_id,target_date,"
            "global_key,http_status,error_code,request_id,duration_ms,fetched_at) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
        )
        params = (
            family,
            entity_type,
            entity_id,
            competition_season_id,
            target_date,
            global_key,
            event["status"],
            event["error_code"],
            event["request_id"],
            event["duration_ms"],
            at,
        )
        try:
            with self.conn.transaction():
                if month is None or month not in self._fetch_log_months:
                    self.conn.execute("SELECT ops.ensure_fetch_log_partition(%s)", (at,))
                self.conn.execute(insert_sql, params)
            if month is not None:
                self._fetch_log_months.add(month)
        except psycopg.errors.CheckViolation:
            if month is None or month not in self._fetch_log_months:
                raise
            self._fetch_log_months.discard(month)
            with self.conn.transaction():
                self.conn.execute("SELECT ops.ensure_fetch_log_partition(%s)", (at,))
                self.conn.execute(insert_sql, params)
            self._fetch_log_months.add(month)
