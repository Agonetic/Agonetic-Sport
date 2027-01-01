"""The competitions Agonetic does not hold.

Apply country exclusions to domestic competitions across all sources. A club
can still appear in a foreign or continental competition. Some countries also
have narrower exclusions by division or provider key. A reviewed operator
plan withdraws all editions; ordinary imports keep the same scope on replay.
"""

from contextlib import contextmanager

# PitchAPI's league keys (core.provider_ids, provider 'pitchapi').
REMOVED = {
    "l_2ApGa4": "J. League (JPN)",
    "l_3fglZv": "J3 League (JPN)",
    "l_2EKrnc": "K League 1 (KOR)",
    "l_271pqa": "K League 2 (KOR)",
    "l_1qpFVw": "Indian Super League (IND)",
    "l_3hW1NO": "Thai League 1 (THA)",
    "l_20pNSc": "Super League (CHN)",
    "l_4dzm4e": "Primera Division (BOL)",
    "l_4FPF2L": "Division Profesional (PAR)",
    "l_3uNwVX": "Liga 1 (PER)",
    "l_1TVRZW": "Primera Division (VEN)",
    "l_3qNjzC": "Liga de Primera (CHI)",
    "l_46aZMC": "Premier League (EGY)",
    "l_1Kknkl": "Premier Soccer League (RSA)",
    "l_3CB6qX": "Saudi First Division (KSA)",
    "l_1SGwQT": "Women's Premier League (KSA)",
    "l_45xKXM": "Virsliga (LVA)",
    "l_1XsMdH": "Allsvenskan (SWE)",
    "l_1rPvVD": "1. Division (DEN)",
    "l_3Tn1kG": "MLS Next Pro (USA)",
    "l_3Kf7Ni": "USL League One (USA)",
}

# open-matchday's folders. Allsvenskan is here too: with PitchAPI's league gone, its copy
# would otherwise be read again (open_matchday.held).
REMOVED_FOLDERS = {
    "CYP_1_first-division": "Cyprus League",
    "KAZ_1_premier-league": "Kazakhstan Premier League",
    "SVN_1_prva-liga": "Prva Liga (SVN)",
    "IRE_2_first-division": "League of Ireland First Division",
    "IRE_3_national-league": "League of Ireland National League",
    "SCO_2_championship": "Scottish Championship",
    "SCO_3_league-one": "Scottish League One",
    "SCO_4_league-two": "Scottish League Two",
    "WAL_2_cymru-north": "Cymru North",
    "WAL_3_cymru-south": "Cymru South",
    "SWE_1_allsvenskan": "Allsvenskan (SWE)",
}

# Historical archives (vega/archives.py), by archive family: the same leagues' past seasons.
REMOVED_ARCHIVES = {
    "engsoccerdata/scotland/2": "Scotland, second tier (Scottish Championship)",
    "engsoccerdata/scotland/3": "Scotland, third tier (Scottish League One)",
    "engsoccerdata/scotland/4": "Scotland, fourth tier (Scottish League Two)",
}


# Competition country, never a participant's nationality. The six other countries
# with excluded divisions explicitly keep their senior divisions and cups.
EXCLUDED_COUNTRIES = frozenset({
    "BOL", "CHI", "CHN", "CYP", "EGY", "IND", "JPN", "KAZ", "KOR",
    "LVA", "NZL", "PAR", "PER", "RSA", "SVN", "SWE", "THA", "VEN",
})
# The public archives use names, including French; providers also use ISO codes.
_COUNTRIES = {
    "BOL": ("Bolivia", "Bolivie"), "CHI": ("Chile", "Chili", "CHL"),
    "CHN": ("China", "Chine"), "CYP": ("Cyprus", "Chypre"), "EGY": ("Egypt", "Égypte"),
    "IND": ("India", "Inde"), "JPN": ("Japan", "Japon"), "KAZ": ("Kazakhstan",),
    "KOR": ("South Korea", "Korea Republic", "Corée du Sud"), "LVA": ("Latvia", "Lettonie"),
    "PAR": ("Paraguay", "PRY"), "PER": ("Peru", "Pérou"), "RSA": ("South Africa", "Afrique du Sud", "ZAF"),
    "SVN": ("Slovenia", "Slovénie"), "SWE": ("Sweden", "Suède"), "THA": ("Thailand", "Thaïlande"),
    "NZL": ("New Zealand", "New_Zealand", "Nouvelle-Zélande", "Nouvelle-Zelande", "Nouvelle Zélande", "Nouvelle Zelande"),
    "VEN": ("Venezuela",),
}
_ALIASES = {alias.upper(): code for code, aliases in _COUNTRIES.items() for alias in aliases}
# Country labels on archived editions and resumed calendars may be ISO alpha-2.
_ALIASES.update({
    "BO": "BOL", "CL": "CHI", "CN": "CHN", "CY": "CYP", "EG": "EGY", "IN": "IND",
    "JP": "JPN", "KZ": "KAZ", "KR": "KOR", "LV": "LVA", "NZ": "NZL", "PY": "PAR",
    "PE": "PER", "ZA": "RSA", "SI": "SVN", "SE": "SWE", "TH": "THA", "VE": "VEN",
})

# Stable source identities for historical rows which lack a country. Do not
# infer the country from a name fragment, e.g. a tournament's host or sponsor.
OPTA_COUNTRIES = {
    "NZ_National_League": "NZL", "NZ_Chatham_Cup": "NZL",
    "Allsvenskan": "SWE", "Svenska_Cupen": "SWE", "Cyprus_First": "CYP",
    "Kazakhstan_Premier": "KAZ", "Slovenian_Liga": "SVN", "Slovenian_Cup": "SVN",
    "J1_League": "JPN", "K_League_1": "KOR",
}


def excluded(country):
    code = country.strip().upper() if isinstance(country, str) else ""
    return _ALIASES.get(code, code) in EXCLUDED_COUNTRIES


def excluded_opta(code, country=None):
    return excluded(country) or excluded(OPTA_COUNTRIES.get(code))


def excluded_folder(folder):
    return folder in REMOVED_FOLDERS or excluded(folder.split("_", 1)[0])


def league_country(item):
    league = item.get("league", item) if isinstance(item, dict) else None
    return league.get("country_code") or league.get("country") if isinstance(league, dict) else None


def league_key(item):
    """The PitchAPI league key of a match or league payload item, or None."""
    if not isinstance(item, dict):
        return None
    league = item.get("league", item)
    if isinstance(league, str):
        return league
    return league.get("id") if isinstance(league, dict) else None


def kept(items):
    """The payload items (matches or leagues) of a league Agonetic holds."""
    return [item for item in items if league_key(item) not in REMOVED and not excluded(league_country(item))]


def _referrers(conn, table):
    """The foreign keys to `table` that block a delete (no ON DELETE action): the child
    table and the column pairs. Read from the catalogue, so a table added later is covered."""
    return conn.execute(
        """SELECT con.conrelid::regclass::text,
                  ARRAY(SELECT quote_ident(a.attname) FROM unnest(con.conkey) WITH ORDINALITY k(n, i)
                        JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.n ORDER BY k.i),
                  ARRAY(SELECT quote_ident(a.attname) FROM unnest(con.confkey) WITH ORDINALITY k(n, i)
                        JOIN pg_attribute a ON a.attrelid = con.confrelid AND a.attnum = k.n ORDER BY k.i)
           FROM pg_constraint con
           WHERE con.contype = 'f' AND con.conparentid = 0 AND con.confrelid = %s::regclass
             AND con.confdeltype IN ('a', 'r') AND con.conrelid <> con.confrelid
           ORDER BY 1""",
        (table,),
    ).fetchall()


def _deletable(conn, table):
    return conn.execute("SELECT has_table_privilege(%s, 'DELETE')", (table,)).fetchone()[0]


def _delete(conn, table, where, params, skip=(), depth=0):
    """Delete the rows of `table` matching `where`, the rows that block it first (but in the
    schemas `skip` names: those are cleared before, by the role that writes them). A table this
    role may not delete from is left alone: _protected found no row of it (FAILURE_MODES.md §35)."""
    if depth > 5:
        raise RuntimeError("PURGE_TOO_DEEP")
    for child, columns, parents in _referrers(conn, table):
        if child.split(".", 1)[0] not in skip and _deletable(conn, child):
            _delete(conn, child, f"({', '.join(columns)}) IN (SELECT {', '.join(parents)} FROM {table} WHERE {where})", params, skip, depth + 1)
    return conn.execute(f"DELETE FROM {table} WHERE {where}", params).rowcount


def _protected(conn, table, where, params, skip=(), depth=0):
    """The tables holding rows that block deleting the rows of `table` matching `where` and that this role may not
    delete from: the reviewed proofs (142, 143, 146) give the collection role SELECT and INSERT only."""
    if depth > 5:
        raise RuntimeError("PURGE_TOO_DEEP")
    found = []
    for child, columns, parents in _referrers(conn, table):
        if child.split(".", 1)[0] in skip:
            continue
        nested = f"({', '.join(columns)}) IN (SELECT {', '.join(parents)} FROM {table} WHERE {where})"
        if not _deletable(conn, child):
            if conn.execute(f"SELECT EXISTS (SELECT 1 FROM {child} WHERE {nested})", params).fetchone()[0]:
                found.append(child)
            continue
        found += _protected(conn, child, nested, params, skip, depth + 1)
    return found


def _clear(calc, table, where, params, depth=0):
    """Delete, in agg, the rows that would block deleting the rows of `table` matching `where`."""
    if depth > 5:
        raise RuntimeError("PURGE_TOO_DEEP")
    for child, columns, parents in _referrers(calc, table):
        nested = f"({', '.join(columns)}) IN (SELECT {', '.join(parents)} FROM {table} WHERE {where})"
        if child.startswith("agg."):
            _delete(calc, child, nested, params, depth=depth + 1)
        else:
            _clear(calc, child, nested, params, depth + 1)


def _scope(conn, competition):
    edition_rows = conn.execute("SELECT id, season_id FROM core.competition_seasons WHERE competition_id = %s", (competition,)).fetchall()
    editions = [r[0] for r in edition_rows]
    seasons = sorted({r[1] for r in edition_rows if r[1] is not None})
    matches = [r[0] for r in conn.execute("SELECT id FROM core.matches WHERE competition_season_id = ANY(%s)", (editions,))]
    return editions, matches, seasons


def _lock(conn):
    return conn.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('vega_scope_purge', 0))").fetchone()[0]


def country_plan(conn):
    """Plan a dedicated, reviewed withdrawal. Never decide from a club's country.

    A source key is a fallback for older competitions with no country. A
    contradictory country is an error, never a reason to delete another league.
    """
    plan = []
    for cid, name, country, keys, archives, pitch_keys, folders in conn.execute(
        """SELECT c.id,c.name,c.country_code,
                  ARRAY(SELECT provider_key FROM core.provider_ids p
                        WHERE p.entity_type='competition' AND p.provider='opta'
                          AND p.entity_id=c.id AND p.is_current ORDER BY provider_key),
                  ARRAY(SELECT DISTINCT archive_country FROM core.competition_seasons s
                        WHERE s.competition_id=c.id AND archive_country IS NOT NULL ORDER BY 1),
                  ARRAY(SELECT provider_key FROM core.provider_ids p
                        WHERE p.entity_type='competition' AND p.provider='pitchapi'
                          AND p.entity_id=c.id AND p.is_current ORDER BY provider_key),
                  ARRAY(SELECT provider_key FROM core.provider_ids p
                        WHERE p.entity_type='competition' AND p.provider='vega'
                          AND p.entity_id=c.id AND p.is_current
                          AND provider_key LIKE 'cup:open-matchday:%%' ORDER BY provider_key)
           FROM core.competitions c
           WHERE NOT c.is_international AND c.kind IS DISTINCT FROM 'international'
           ORDER BY c.id"""
    ):
        countries = {OPTA_COUNTRIES[k] for k in keys if k in OPTA_COUNTRIES}
        labels = [country, *archives, *(key.rsplit(":", 1)[-1].split("_", 1)[0] for key in folders)]
        for label in labels:
            if label and label.strip():
                value = label.strip().upper()
                countries.add(_ALIASES.get(value, value))
        if not countries.intersection(EXCLUDED_COUNTRIES):
            continue
        if len(countries) != 1:
            raise RuntimeError("COUNTRY_CONFLICT")
        editions, matches, seasons = _scope(conn, cid)
        plan.append(dict(competition=cid, name=name, country=countries.pop(), keys=keys,
                         editions=sorted(editions), matches=sorted(matches), seasons=seasons,
                         country_code=country, archives=archives, pitch_keys=pitch_keys, folders=folders))
    return plan


def _signature(plan):
    import hashlib
    import json
    from . import match_reports

    payload = [plan, sorted(EXCLUDED_COUNTRIES), sorted(match_reports.removed_codes())]
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def operate(token=None):
    """Use only the worker's existing limited roles. Never take IDs from a caller."""
    import os
    from .store import connect

    with connect(os.environ["V2_DATABASE_URL"]) as conn:
        plan = country_plan(conn)
        signature = _signature(plan)
        if token is None:
            targets = [dict(id=row["competition"], country=row["country"], name=row["name"],
                            matches=len(row["matches"]), editions=len(row["editions"])) for row in plan]
            return dict(status="ok", sha256=signature, targets=targets)
        if token != signature:
            return dict(status="changed")
        with connect(os.environ["V2_CALC_DATABASE_URL"]) as calc:
            removed = purge(conn, calc, country_plan=plan)
        return dict(status="ok", sha256=signature, removed=removed)


def _check_targets(expected, editions, matches):
    if sorted(editions) != expected["editions"] or sorted(matches) != expected["matches"]:
        raise RuntimeError("COUNTRY_PLAN_CHANGED")


def _calculated(calc, editions, matches, seasons):
    # These derived rows do not follow a foreign key. Player rankings can
    # refer to the preceding edition of a calendar-year league.
    for table in ("league_round_matches", "match_forecasts", "match_pages", "team_elo", "player_power_matches",
                  "round_teams", "match_zeros", "player_grade_exclusions", "match_forecast_terms", "shot_trajectories",
                  "player_match_grades", "pass_link_rechecks"):
        if table in ("league_round_matches", "match_forecasts", "match_pages"):
            calc.execute(f"DELETE FROM agg.{table} WHERE match_id=ANY(%s)", (matches,))
        else:
            window = sorted({s + offset for s in seasons for offset in (-1, 0, 1)})
            calc.execute(f"DELETE FROM agg.{table} WHERE season_id=ANY(%s::smallint[]) AND match_id=ANY(%s)", (window, matches))
    for table in ("team_attacking_zones", "team_conceded_by_position", "withdrawn_round_teams"):
        calc.execute(f"DELETE FROM agg.{table} WHERE competition_season_id=ANY(%s)", (editions,))


def _reports(conn, plan):
    from . import match_reports
    from .weekly import withdraw_editions

    mids = [mid for row in plan for mid in row["matches"]]
    codes = sorted(match_reports.removed_codes())
    if conn.execute("""SELECT 1 FROM ops.provider_games WHERE competition_code=ANY(%s)
                         AND match_id IS NOT NULL AND NOT (match_id=ANY(%s)) LIMIT 1""", (codes, mids)).fetchone():
        raise RuntimeError("SHARED_REPORT_CODE")
    conn.execute("""DELETE FROM ops.transfermarkt_reads WHERE
                 (kind='fixtures' AND split_part(provider_key,':',1)=ANY(%s))
                 OR (kind='report' AND provider_key IN
                    (SELECT game_key FROM ops.provider_games WHERE match_id=ANY(%s) OR competition_code=ANY(%s)))""",
                 (codes, mids, codes))
    conn.execute("DELETE FROM ops.provider_games WHERE match_id=ANY(%s) OR competition_code=ANY(%s)", (mids, codes))
    keys = [key for row in plan for key in row["pitch_keys"]]
    withdraw_editions(conn, league_keys=keys)
    # The independent result journal retains only a withdrawal to prevent
    # a delayed response from making the fixture visible again.
    conn.execute("""UPDATE ops.independent_fixture_results SET status='withdrawn',
                     observed_at=greatest(observed_at,clock_timestamp()),competition_key=NULL,
                     season_label=NULL,match_date=NULL,home_key=NULL,away_key=NULL,
                     home_name=NULL,away_name=NULL,home_score=NULL,away_score=NULL
                   WHERE competition_key=ANY(%s) OR match_key IN (
                     SELECT provider_key FROM core.provider_ids WHERE provider='pitchapi'
                       AND entity_type='match' AND entity_id=ANY(%s))""", (keys, mids))


def _details(conn, row):
    """Remove unkeyed report, lineup and action rows for the reviewed IDs only."""
    from .panna.catalog import UNINDEXED_MIG188_TEAM_TABLES

    mids, seasons = row["matches"], row["seasons"]
    for table in ("match_report_actions", "match_reports", "opta_goal_figures", "family_provenance",
                  "match_observations", "stat_observations", "live_discrepancies", "weekly_fixtures"):
        conn.execute(f"DELETE FROM ops.{table} WHERE match_id=ANY(%s)", (mids,))
    assets = ["events_" + code + ".parquet" for code in row["keys"]]
    conn.execute("DELETE FROM ops.action_publications WHERE match_id=ANY(%s) OR (match_id IS NULL AND asset_name=ANY(%s))",
                 (mids, assets))
    conn.execute("DELETE FROM ops.panna_sync_state WHERE release_tag='opta-latest' AND asset_name=ANY(%s)", (assets,))
    for table in (*UNINDEXED_MIG188_TEAM_TABLES, "understat_match_stats"):
        # Limit the transition table of the pass-link trigger to a few matches.
        batch = 8 if table == "match_actions" else 128
        for start in range(0, len(mids), batch):
            conn.execute(f"DELETE FROM core.{table} WHERE season_id=ANY(%s::smallint[]) AND match_id=ANY(%s)",
                         (seasons, mids[start:start+batch]))
    for table in ("fetch_log", "parse_failures"):
        conn.execute(f"""DELETE FROM ops.{table} WHERE competition_season_id=ANY(%s)
                        OR (entity_type='match' AND entity_id=ANY(%s))
                        OR (entity_type='competition' AND entity_id=%s)""", (row["editions"], mids, row["competition"]))
    conn.execute("""DELETE FROM ops.resource_versions WHERE
                    (resource_kind='match' AND resource_id=ANY(%s))
                    OR (resource_kind='competition_season' AND resource_id=ANY(%s))""", (mids, row["editions"]))


def _withdraw(conn, competition, matches):
    # Only the two scoped deletions are operator corrections. Leave the
    # baseline and approvals for every unrelated key unchanged.
    old, = conn.execute("SELECT current_setting('vega.identity_correction',true)").fetchone()
    conn.execute("SELECT set_config('vega.identity_correction','country-scope',true)")
    conn.execute("""DELETE FROM core.provider_ids WHERE (entity_type='match' AND entity_id=ANY(%s))
                    OR (entity_type='competition' AND entity_id=%s)""", (matches, competition))
    conn.execute("SELECT set_config('vega.identity_correction',%s,true)", (old or "",))


def _blocking(conn, competition, editions, matches):
    return sorted(set(
        _protected(conn, "core.matches", "id = ANY(%s)", (matches,), ("agg",))
        + _protected(conn, "core.rounds", "competition_season_id = ANY(%s)", (editions,), ("agg",))
        + _protected(conn, "core.competition_seasons", "id = ANY(%s)", (editions,), ("agg",))
        + _protected(conn, "core.competitions", "id = %s", (competition,), ("agg",))))


def _reviewed(expected, conn):
    if country_plan(conn) != expected:
        raise RuntimeError("COUNTRY_PLAN_CHANGED")
    return {r["competition"]: r for r in expected}


@contextmanager
def _locked_plan(conn, country_plan):
    """The daily sweep only handles legacy keys. A separate operator run
    withdraws countries under a reviewed plan, excluding both importers."""
    if country_plan is None:
        yield None
        return
    with conn.transaction():
        conn.execute("SET LOCAL lock_timeout='3s'")
        if not _lock(conn):
            raise RuntimeError("PURGE_BUSY")
        for lock in ("vega_v2_panna_sync", "vega_v2_backfill_planner"):
            if not conn.execute("SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0))", (lock,)).fetchone()[0]:
                raise RuntimeError("COLLECTION_BUSY")
        approved = _reviewed(country_plan, conn)
        if not approved:
            yield {}
            return
        ids = sorted(approved)
        # Pin the exact ownership and edition set before either role writes.
        conn.execute("SELECT id FROM core.competitions WHERE id=ANY(%s) ORDER BY id FOR UPDATE", (ids,))
        conn.execute("""SELECT entity_id FROM core.provider_ids WHERE entity_type='competition'
                        AND entity_id=ANY(%s) ORDER BY entity_id,provider,provider_key FOR UPDATE""", (ids,))
        conn.execute("""SELECT id FROM core.competition_seasons WHERE competition_id=ANY(%s)
                        ORDER BY id FOR UPDATE""", (ids,))
        # Deleting calculated grades and zeros queues a dated-player refresh.
        # Its foreign key needs KEY SHARE on the match from the other session.
        # Pin the row against edits and deletion, then upgrade after calculation.
        conn.execute("""SELECT id FROM core.matches WHERE competition_season_id=ANY(%s)
                        ORDER BY id FOR NO KEY UPDATE""", ([eid for row in country_plan for eid in row["editions"]],))
        _reviewed(country_plan, conn)
        for row in country_plan:
            if _blocking(conn, row["competition"], row["editions"], row["matches"]):
                raise RuntimeError("PROTECTED_COMPETITION")
        _reports(conn, country_plan)
        # Reuse the immutable removal ledger. No scores, teams or names.
        conn.execute("""INSERT INTO ops.archive_removals(kind,id,season_id,archive_key,plan_sha256)
                        SELECT 'match',id,season_id,'country-scope',%s FROM core.matches
                        WHERE competition_season_id=ANY(%s)""",
                     (_signature(country_plan), [eid for row in country_plan for eid in row["editions"]]))
        yield approved


def _player_reads():
    """Match roles that can be the only sighting of a player, including the two ends of a substitution or pass."""
    from .panna.catalog import UNINDEXED_MIG188_TEAM_TABLES

    # The common families have an index starting with the player. Check the
    # secondary roles in bulk only for people still missing after that pass.
    indexed, others = [], []
    leaving = []
    roles = {
        "player_match_stats": ("player_id",),
        "lineup_players": ("player_id",),
        "player_match_half_stats": ("player_id",),
        "player_match_advanced": ("player_id",),
        "player_heatmaps": ("player_id",),
        "shots": ("player_id", "keeper_id"),
        "match_events": ("player_id", "related_player_id"),
        "pass_network_nodes": ("player_id",),
        "pass_network_edges": ("from_player_id", "to_player_id"),
        "player_physical_match": ("player_id",),
        **dict.fromkeys(UNINDEXED_MIG188_TEAM_TABLES, ("player_id",)),
    }
    for table, columns in roles.items():
        value = columns[0] if len(columns) == 1 else f"unnest(ARRAY[{', '.join(columns)}])"
        read = f"SELECT {value} AS player_id FROM core.{table} d WHERE d.season_id = %(season)s"
        leaving.append(read + " AND d.match_id = ANY(%(matches)s)")
        target = others if table in ("match_events", "pass_network_nodes", "pass_network_edges", "player_physical_match",
                                     "opta_shot_aggregates", "fbref_shots", "understat_shots") else indexed
        read += " AND (" + " OR ".join(f"{col}=ANY(%(players)s)" for col in columns) + ")"
        # Native details can outlive a fixture. Check the unique match key
        # after filtering the players, without driving a scan from every match.
        if table in UNINDEXED_MIG188_TEAM_TABLES:
            read += " AND d.season_id = (SELECT m.season_id FROM core.matches m WHERE m.id=d.match_id)"
        target.append(read)
    leaving.append("SELECT player_id FROM core.international_goals WHERE match_id=ANY(%(matches)s)")

    def distinct(parts):
        return "SELECT DISTINCT player_id FROM (" + " UNION ALL ".join(parts) + ") sightings WHERE player_id IS NOT NULL"

    return distinct(leaving), distinct(indexed), distinct(others)


def _departing_profiles(conn, matches):
    """Read each fixture's actors before the withdrawal clears its native details."""
    teams, players, by_season = set(), set(), {}
    for season, mid, home, away in conn.execute(
        "SELECT season_id,id,home_team_id,away_team_id FROM core.matches WHERE id=ANY(%s)", (matches,)
    ):
        teams.update((home, away))
        by_season.setdefault(season, []).append(mid)
    if by_season:
        leaving, _, _ = _player_reads()
        # Bound the match_actions input even for an entire country.
        for season, mids in by_season.items():
            for start in range(0, len(mids), 32):
                players.update(p for p, in conn.execute(leaving, {"season": season, "matches": mids[start:start+32]}))
    return sorted(teams - {None}), sorted(players)


def _uncovered_players(conn, players):
    """Any retained match in any season keeps the player's existing job and monthly profile."""
    pending = {p for p, in conn.execute(
        """SELECT entity_id FROM ops.reference_state WHERE provider='pitchapi' AND entity_type='player'
           AND entity_id=ANY(%s)""", (players,))}
    if not pending:
        return []
    pending.difference_update(p for p, in conn.execute(
        "SELECT player_id FROM core.international_goals WHERE player_id=ANY(%s)", (sorted(pending),)))
    seasons = [s for s, in conn.execute("SELECT DISTINCT season_id FROM core.competition_seasons ORDER BY 1 DESC")]
    _, indexed, others = _player_reads()
    for query in (indexed, others):
        for season in seasons:
            if not pending:
                return []
            pending.difference_update(p for p, in conn.execute(query, {"season": season, "players": sorted(pending)}))
    return sorted(pending)


def purge(conn, calc, *, country_plan=None):
    """Remove from the base every competition of the lists above, one competition at a time:
    its matches (with everything that cascades from them: statistics, events, line-ups,
    watches…), rounds, editions (standings, aggregates, projections, jobs) and the competition
    (league levels, player honours, action values), with their provider ids. Teams and players
    stay: they may play elsewhere. Returns the counts removed ({} when nothing is left).

    Two connections, as the roles are (017_roles.sql): `calc` (vega_calc, writes agg) first
    clears the calculations' rows and sends the seasons' player rankings to be ranked again;
    then `conn` (vega_collect, writes core and ops, cannot read agg) removes the rest. A row
    the calculations write again in between makes the second step fail on its foreign key:
    nothing of it is written, and the next daily pass tries again.

    A competition a row of a table the collection role may not delete from names (a reviewed
    proof: 142, 143, 146) is held before either half runs: nothing of it is removed, agg
    included; it is printed with the tables and counted as `held` (FAILURE_MODES.md §35)."""
    with _locked_plan(conn, country_plan) as approved:
        folders = ["cup:open-matchday:" + folder for folder in REMOVED_FOLDERS] + ["archive:" + family for family in REMOVED_ARCHIVES]
        competitions = sorted(approved) if approved is not None else [
            row[0]
            for row in conn.execute(
                """SELECT DISTINCT entity_id FROM core.provider_ids WHERE entity_type = 'competition'
                   AND ((provider = 'pitchapi' AND provider_key = ANY(%s)) OR (provider = 'vega' AND provider_key = ANY(%s)))
                   ORDER BY 1""",
                (list(REMOVED), folders),
            )
        ]
        counts = {}
        for competition in competitions:
            with conn.transaction():
                editions, matches, _ = _scope(conn, competition)
                protected = [] if approved is not None else _blocking(conn, competition, editions, matches)
            if protected:
                print(f"scope purge held competition={competition} tables={','.join(protected)}", flush=True)
                counts["held"] = counts.get("held", 0) + 1
                continue
            with calc.transaction():
                if approved is not None:
                    calc.execute("SET LOCAL lock_timeout='3s'")
                if approved is None and not _lock(calc):
                    break  # another task purges now
                editions, matches, seasons = _scope(calc, competition)
                if approved is not None:
                    _check_targets(approved[competition], editions, matches)
                # Each season these matches were played in is ranked again (power.stale_rankings):
                # a past season's player ranking is otherwise never computed again, and its
                # players from these leagues would stay in it. The club Elo is rebuilt every run.
                calc.execute(
                    """UPDATE agg.power_runs SET method_version = 'purged' WHERE kind = 'players' AND status = 'published'
                       AND season_id IN (
                           SELECT season_id FROM core.matches WHERE id = ANY(%(matches)s)
                           UNION
                           SELECT season_id - 1 FROM core.matches
                           WHERE id = ANY(%(matches)s) AND match_date < make_date(season_id, 8, 1)
                           UNION
                           SELECT pp.season_id FROM agg.player_power_matches pp
                           JOIN core.matches m ON m.id = pp.match_id
                           WHERE m.id = ANY(%(matches)s) AND pp.season_id = m.season_id - 1)""",
                    {"matches": matches},
                )
                if approved is not None:
                    _calculated(calc, editions, matches, seasons)
                _clear(calc, "core.matches", "id = ANY(%s)", (matches,))
                _clear(calc, "core.rounds", "competition_season_id = ANY(%s)", (editions,))
                _clear(calc, "core.competition_seasons", "id = ANY(%s)", (editions,))
                _clear(calc, "core.competitions", "id = %s", (competition,))
            with conn.transaction():
                if not _lock(conn):
                    break
                editions, matches, seasons = _scope(conn, competition)
                if approved is not None:
                    _check_targets(approved[competition], editions, matches)
                    conn.execute("SELECT id FROM core.matches WHERE id=ANY(%s) ORDER BY id FOR UPDATE", (matches,))
                    if _blocking(conn, competition, editions, matches):
                        raise RuntimeError("PROTECTED_COMPETITION")
                teams, players = _departing_profiles(conn, matches)
                if approved is not None:
                    _details(conn, approved[competition])
                # Ids held without a foreign key.
                conn.execute(
                    """DELETE FROM ops.fetch_jobs WHERE (entity_type = 'match' AND entity_id = ANY(%s))
                       OR (entity_type = 'competition' AND entity_id = %s)""",
                    (matches, competition),
                )
                if approved is not None:
                    _withdraw(conn, competition, matches)
                else:
                    conn.execute(
                        """DELETE FROM core.provider_ids WHERE (entity_type = 'match' AND entity_id = ANY(%s))
                           OR (entity_type = 'competition' AND entity_id = %s)""",
                        (matches, competition),
                    )
                removed = {"matches": _delete(conn, "core.matches", "id = ANY(%s)", (matches,), ("agg",))}
                _delete(conn, "core.rounds", "competition_season_id = ANY(%s)", (editions,), ("agg",))
                removed["editions"] = _delete(conn, "core.competition_seasons", "id = ANY(%s)", (editions,), ("agg",))
                removed["competitions"] = _delete(conn, "core.competitions", "id = %s", (competition,), ("agg",))
                # A team or player seen only there is no longer read every month (profiles.enqueue_due):
                # its profile stays, and a match of ours that names it again queues it again
                # (profiles.queue_first_seen).
                # Take jobs before state, in the same order as a leased profile write. Keep
                # work for any club or player still followed in another competition.
                players = _uncovered_players(conn, players)
                jobs = [job for job, in conn.execute(
                    """SELECT j.id FROM ops.fetch_jobs j JOIN ops.reference_state r
                         ON r.provider='pitchapi' AND r.entity_type=j.entity_type AND r.entity_id=j.entity_id
                       WHERE j.lane='reference' AND j.state<>'done'
                         AND ((j.entity_type='team' AND j.entity_id=ANY(%s))
                           OR (j.entity_type='player' AND j.entity_id=ANY(%s)))
                       ORDER BY j.id FOR UPDATE OF j""", (teams, players))]
                conn.execute(
                    """DELETE FROM ops.reference_state r WHERE r.provider = 'pitchapi' AND r.entity_type = 'team' AND r.entity_id = ANY(%s)
                       AND NOT EXISTS (SELECT 1 FROM core.matches m WHERE m.home_team_id = r.entity_id)
                       AND NOT EXISTS (SELECT 1 FROM core.matches m WHERE m.away_team_id = r.entity_id)""",
                    (teams,),
                )
                conn.execute(
                    """DELETE FROM ops.reference_state r WHERE r.provider = 'pitchapi' AND r.entity_type = 'player' AND r.entity_id = ANY(%s)""",
                    (players,),
                )
                if jobs:
                    conn.execute(
                        """DELETE FROM ops.fetch_jobs j WHERE j.id=ANY(%s)
                           AND NOT EXISTS (SELECT 1 FROM ops.reference_state r WHERE r.provider='pitchapi'
                                           AND r.entity_type=j.entity_type AND r.entity_id=j.entity_id)""", (jobs,))
            for key, value in removed.items():
                counts[key] = counts.get(key, 0) + value
        return counts
