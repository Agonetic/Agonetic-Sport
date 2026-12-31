"""Reconcile the actions of an asset by game, including old and newly linked games."""

from collections import Counter, defaultdict
import hashlib

import pyarrow.parquet as pq

from .ingest import _opta_effective_match_map, _opta_team_map, _opta_player_map, _only_matches, safe_bigint, safe_str

# Exclude release dates, technical columns and translated names.
_COLUMNS = (
    "match_id",
    "event_id",
    "team_id",
    "player_id",
    "period_id",
    "minute",
    "second",
    "type_id",
    "outcome",
    "x",
    "y",
    "end_x",
    "end_y",
    "qualifier_json",
)


def allowed_players(conn):
    """Use the same identity holds for daily, historical and standalone loads."""
    from .native_identity import _identity_holds

    holds = _identity_holds(conn, "player")
    return {key: pid for key, pid in _opta_player_map(conn).items() if not holds.blocked(key, pid)}


def relinked(conn, asset):
    """Index a current file once on upgrade, then revisit moved identities."""
    return (
        conn.execute(
            """
        SELECT 1 FROM ops.panna_sync_state previous
        WHERE previous.asset_name=%s AND previous.release_tag='opta-latest'
          AND previous.rows_processed>0 AND previous.status='ok'
          AND NOT EXISTS (SELECT 1 FROM ops.action_publications WHERE asset_name=previous.asset_name)
        UNION ALL
        SELECT 1 FROM ops.action_publications a
        LEFT JOIN core.provider_ids p ON p.entity_type='match' AND p.provider='opta'
          AND p.provider_key=a.match_key AND p.is_current
        LEFT JOIN core.matches m ON m.id=p.entity_id
        WHERE a.asset_name=%s AND (a.match_id,a.season_id) IS DISTINCT FROM (m.id,m.season_id)
        LIMIT 1""",
            (asset, asset),
        ).fetchone()
        is not None
    )


COUNT_CHECK = ":action-counts"


def previous_hold(conn, asset):
    """Check pre-upgrade holds once, even if the supplier republishes the same bytes."""
    row = conn.execute(
        """SELECT asset_sha256 FROM ops.panna_sync_state p
           WHERE release_tag='opta-latest' AND asset_name=%s AND status='ok'
             AND position(%s in coalesce(checkpoint,''))=0
             AND EXISTS (SELECT 1 FROM ops.action_publications a WHERE a.asset_name=p.asset_name AND a.held)""",
        (asset, COUNT_CHECK),
    ).fetchone()
    return (row[0] or "").lower().removeprefix("sha256:") if row else None


def _complete_ids(pf, candidates, counts):
    """Only matching event identifiers can disprove a suspected missing tail.

    Older numbering can start at one or have gaps. Do not weaken the hold
    when a replacement has the right length but different or missing IDs.
    """
    if not candidates or "event_id" not in pf.schema_arrow.names:
        return set()
    # Different actions can reuse one event number. For a growing stream
    # compare the action as well, so a replayed block cannot pass as growth.
    growing = {key for key, ids in candidates.items() if counts[key] > len(ids)}
    columns = ["match_id", "event_id"]
    if growing:
        columns.extend(name for name in _COLUMNS[2:8] if name in pf.schema_arrow.names)
    seen = defaultdict(set)
    actions = defaultdict(set)
    ambiguous = set()
    for batch in pf.iter_batches(batch_size=50000, columns=columns):
        batch = _only_matches(batch, candidates.__contains__)
        for row in zip(*(col.to_pylist() for col in batch.columns)):
            key = safe_str(row[0])
            eid = safe_bigint(row[1], strict_exact=True)
            if eid is None:
                ambiguous.add(key)
            if key in growing:
                action = (eid, *row[2:])
                if action in actions[key]:
                    ambiguous.add(key)
                actions[key].add(action)
            seen[key].add(eid)
    return {key for key, ids in candidates.items() if key not in ambiguous and ids <= seen[key]}


def inspect(conn, path, asset, *, recent_days, started, held_only=False):
    """Preflight a verified file without changing the last good publication.

    Hash the fields the loader can actually import, in file order. Include
    resolved ids: an unchanged event can now identify a player. A first
    incremental pass checks the lengths of games predating this index too.
    """
    games = _opta_effective_match_map(conn)
    teams, players = _opta_team_map(conn), allowed_players(conn)
    previous = {
        k: (mid, sid, n, bytes(d), held)
        for k, mid, sid, n, d, held in conn.execute(
            """SELECT match_key,match_id,season_id,action_count,fingerprint,held
           FROM ops.action_publications WHERE asset_name=%s""",
            (asset,),
        )
    }
    review = {k for k,state in previous.items() if state[-1]} if held_only else None
    counts = Counter()
    end = {}
    located = set()
    incomplete = defaultdict(set)
    blocks = defaultdict(hashlib.sha256)
    repeats = Counter()
    fingerprints = defaultdict(hashlib.sha256)
    pf = pq.ParquetFile(path)
    fields = [k for k in _COLUMNS if k in pf.schema_arrow.names]
    for batch in pf.iter_batches(batch_size=50000, columns=fields):
        if review is not None:
            batch = _only_matches(batch, review.__contains__)
            if not batch.num_rows:
                continue
        columns = batch.to_pydict()
        for row in zip(*(columns.get(k) if k in columns else [None] * batch.num_rows for k in _COLUMNS)):
            key = safe_str(row[0])
            if not key:
                continue
            counts[key] += 1
            end[key] = row[1]
            if row[7] == 1:
                if (
                    row[8] in (0, 1)
                    and row[4] in (1, 2, 3, 4)
                    and None not in row[2:7]
                    and all(isinstance(v, (int, float)) and float(v).is_integer() for v in row[5:7])
                    and 0 <= row[5] <= 32767 and 0 <= row[6] < 60
                    and all(isinstance(v, (int, float)) and 0 <= v <= 100 for v in row[9:13])
                ):
                    located.add(key)
                else:
                    incomplete[key].add(row[1])
            data = repr((*row[1:], teams.get(safe_str(row[2])), players.get(safe_str(row[3])))).encode()
            fingerprints[key].update(data)
            prior = previous.get(key)
            if prior and prior[2] > 0:
                blocks[key].update(data)
                if counts[key] % prior[2] == 0:
                    if blocks[key].digest() == prior[3]:
                        repeats[key] += 1
                    blocks[key] = hashlib.sha256()
    published = {}
    lost_locations = set()
    candidates = {}
    actual_counts = {}
    if counts:
        by_season = defaultdict(set)
        for key in counts.keys() & games.keys():
            mid, sid = games[key]
            by_season[sid].add(mid)
        # Check only affected games. A broken event cannot displace
        # an already traceable pass, even if the other 900 are intact.
        broken = {
            games[k][0]: incomplete[k]
            for k in counts.keys() & games.keys()
            if k not in located
            or (
                k in incomplete
                and (k not in previous or previous[k][-1] or previous[k][3] != fingerprints[k].digest()
                     or games[k] != previous[k][:2])
            )
        }
        for sid, ids in by_season.items():
            suspects = ids & broken.keys()
            if suspects:
                for mid, event in conn.execute(
                    """
                    SELECT match_id,event_id FROM core.match_actions
                    WHERE season_id=%s AND match_id=ANY(%s) AND type_code=1
                      AND period_code BETWEEN 1 AND 4 AND outcome_code IN (0,1)
                      AND minute >= 0 AND second BETWEEN 0 AND 59
                      AND x BETWEEN 0 AND 100 AND y BETWEEN 0 AND 100
                      AND end_x BETWEEN 0 AND 100 AND end_y BETWEEN 0 AND 100
                    """,
                    (sid, sorted(suspects)),
                ):
                    if not broken[mid] or event in broken[mid] or None in broken[mid]:
                        lost_locations.add(mid)
            published.update(
                conn.execute(
                    """
                SELECT k, ARRAY[t.ordinal+1,t.event_id] FROM unnest(%(ids)s::integer[]) k
                CROSS JOIN LATERAL (SELECT ordinal,event_id FROM core.match_actions a
                  WHERE a.season_id=%(sid)s AND a.match_id=k ORDER BY a.ordinal DESC LIMIT 1) t""",
                    {"sid": sid, "ids": sorted(ids)},
                ).fetchall()
            )
        # Keep the indexed last-event probe for ordinary games. Read the
        # actual rows only when that probe suspects a cut or repeated block.
        verify = defaultdict(list)
        for key in counts.keys() & games.keys():
            mid, sid = games[key]
            limit = published.get(mid, (0, None))[0]
            known = previous.get(key)
            baseline = known[2] if known and known[2] else limit
            if limit and (held_only or counts[key] < limit or counts[key] >= 2 * min(limit, baseline) or repeats[key] >= 2):
                verify[sid].append(key)
        for sid, keys in verify.items():
            stored = defaultdict(list)
            for mid, event in conn.execute(
                """SELECT match_id,event_id FROM core.match_actions
                   WHERE season_id=%s AND match_id=ANY(%s)""", (sid, sorted({games[k][0] for k in keys})),
            ):
                stored[mid].append(event)
            for key in keys:
                mid = games[key][0]
                ids = stored[mid]
                actual_counts[mid] = len(ids)
                if ids and len(ids) <= counts[key] and None not in ids and len(set(ids)) == len(ids):
                    candidates[key] = set(ids)
    complete = _complete_ids(pf, candidates, counts)
    from .ingest import _settled_historical_matches

    settled = _settled_historical_matches(conn, recent_days, sync_started_at=started)
    states, selected = [], set()
    for key, n in counts.items():
        mid, sid = games.get(key, (None, None))
        digest = fingerprints[key].digest()
        upper, last = published.get(mid, (0, None))
        previous_count = actual_counts.get(mid, upper)
        # A withdrawn event inside a finished stream is a correction. Losing the
        # end of the stream, or repeating whole blocks, needs a better release.
        held = (
            mid in lost_locations
            or (mid in actual_counts and key not in complete
                and (held_only or n >= previous_count or last is None or end[key] != last))
            or (previous_count and n >= 2 * previous_count and repeats[key] >= 2)
        )
        held = bool(held)
        state = mid, sid, n, digest, held
        if mid and not held and (mid not in settled or state != previous.get(key) or not published.get(mid)):
            selected.add(key)
        states.append((asset, key, *state))
    return selected, states


def remember(conn, asset, states):
    """Called after the actions and their periods have been published successfully."""
    if not states:
        return
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO ops.action_publications AS a
              (asset_name,match_key,match_id,season_id,action_count,fingerprint,held)
            VALUES (%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (asset_name,match_key) DO UPDATE SET
              match_id=excluded.match_id, season_id=excluded.season_id,
              action_count=CASE WHEN excluded.held THEN a.action_count ELSE excluded.action_count END,
              fingerprint=CASE WHEN excluded.held THEN a.fingerprint ELSE excluded.fingerprint END,
              pending_players=true,
              held=excluded.held, observed_at=now()
            WHERE (a.match_id,a.season_id,a.held) IS DISTINCT FROM
              (excluded.match_id,excluded.season_id,excluded.held) OR
              (NOT excluded.held AND (a.action_count,a.fingerprint) IS DISTINCT FROM
              (excluded.action_count,excluded.fingerprint))
        """,
            states,
        )


def resolve_players(conn, asset):
    """Check each stored stream once, then only those still waiting for a player.
    Both the current key and the match sheet must establish the same player.
    """
    from .ingest import _publish_matches_tx, _lock_and_verify_current_opta_matches

    groups = defaultdict(list)
    for sid, mid, key in conn.execute(
        """
        SELECT season_id, match_id, match_key FROM ops.action_publications
        WHERE asset_name=%s AND pending_players AND NOT held AND match_id IS NOT NULL
        ORDER BY season_id,match_id""",
        (asset,),
    ):
        groups[sid].append((key, mid))
    people = None
    written = 0
    for sid, pairs in groups.items():
        for offset in range(0, len(pairs), 100):
            batch = pairs[offset : offset + 100]
            mids = [m for _, m in batch]
            rows = conn.execute(
                """SELECT DISTINCT a.match_id,a.team_id,a.source_player_key
                    FROM core.match_actions a WHERE a.season_id=%s AND a.match_id=ANY(%s)
                    AND a.player_id IS NULL AND a.source_player_key IS NOT NULL""",
                (sid, mids),
            ).fetchall()
            if rows and people is None:
                people = allowed_players(conn)
            with conn.transaction():
                touched = set()
                current = {
                    mid
                    for _, mid in _lock_and_verify_current_opta_matches(
                        conn, {(k, m) for k, m in batch if any(r[0] == m for r in rows)}
                    )
                }
                for mid, team, key in rows:
                    pid = people.get(key)
                    if mid not in current or not pid or not team:
                        continue
                    result = conn.execute(
                        """
                        UPDATE core.match_actions a SET player_id=%(pid)s,source_player_key=NULL
                        FROM core.matches m,core.provider_ids p,core.lineup_players l
                        WHERE a.season_id=%(sid)s AND a.match_id=%(mid)s AND a.team_id=%(team)s
                          AND a.player_id IS NULL AND a.source_player_key=%(key)s
                          AND p.entity_type='player' AND p.provider='opta' AND p.provider_key=%(key)s
                          AND p.is_current AND p.entity_id=%(pid)s
                          AND m.id=a.match_id AND m.season_id=a.season_id AND a.team_id IN (m.home_team_id,m.away_team_id)
                          AND l.season_id=%(sid)s AND l.match_id=a.match_id AND l.player_id=p.entity_id AND l.team_id=a.team_id
                          AND NOT EXISTS (SELECT 1 FROM core.lineup_players other WHERE other.season_id=%(sid)s
                              AND other.match_id=a.match_id AND other.player_id=p.entity_id AND other.team_id<>a.team_id)
                        """,
                        dict(sid=sid, mid=mid, team=team, pid=pid, key=key),
                    )
                    if result.rowcount:
                        written += result.rowcount
                        touched.add((sid, mid))
                if touched:
                    _publish_matches_tx(conn, touched)
                conn.execute(
                    """UPDATE ops.action_publications p SET pending_players=false
                    WHERE p.asset_name=%s AND p.season_id=%s AND p.match_id=ANY(%s) AND p.pending_players
                      AND NOT EXISTS (SELECT 1 FROM core.match_actions a WHERE a.season_id=%s
                        AND a.match_id=p.match_id AND a.player_id IS NULL AND a.source_player_key IS NOT NULL)""",
                    (asset, sid, mids, sid),
                )
    return written
