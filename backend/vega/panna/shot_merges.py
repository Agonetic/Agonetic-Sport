"""One-to-one reconciliation of the two shot tables during a fixture merge.

c is the fixture being kept and d the one being retired. The first three
passes fill missing facts. The fourth decides which d rows still need
their own slot. A compatible pair need not cover all of d's evidence.
"""

from typing import NamedTuple

from psycopg import sql


class _Passes(NamedTuple):
    same_key: sql.Composed
    keyed_donor: sql.Composed
    unkeyed_donor: sql.Composed
    reservations: sql.Composed


def _passes(table, key, natural, details, *, row_order, donor_order, timestamp=False):
    facts = natural + details

    def columns(names, alias=None):
        return sql.SQL(", ").join(sql.Identifier(alias, name) if alias else sql.Identifier(name) for name in names)

    def exact(left, right, names):
        return sql.SQL(" AND ").join(
            sql.SQL("{} IS NOT DISTINCT FROM {}").format(sql.Identifier(left, name), sql.Identifier(right, name))
            for name in names
        )

    def compatible(left, right, names):
        return sql.SQL(" AND ").join(
            sql.SQL("({0} IS NULL OR {1} IS NULL OR {0} = {1})").format(sql.Identifier(left, name), sql.Identifier(right, name))
            for name in names
        )

    def covered(names):
        # A non-null fact from d must already be present in c before d can be suppressed.
        return sql.SQL(" AND ").join(
            sql.SQL("(d.{0} IS NULL OR c.{0} = d.{0})").format(sql.Identifier(name)) for name in names
        )

    def enrich(names):
        updates = [sql.SQL("{0} = coalesce(c.{0}, m.{0})").format(sql.Identifier(name)) for name in names]
        if timestamp:
            updates.append(sql.SQL("updated_at = now()"))
        return sql.SQL(", ").join(updates)

    common = dict(
        table=sql.Identifier("core", table), key=sql.Identifier(key),
        keeper=columns(row_order, "c"), donor=columns(donor_order, "d"),
        other_c=exact("c2", "c", natural), other_d=exact("d2", "d", natural),
        enrich_details=enrich(details),
    )

    # A shared provider key can fill even the natural fields, but only
    # if each shot has one compatible counterpart in the other report.
    same_key = sql.SQL("""
        WITH same_key_pairs AS (
            SELECT c.shot_no AS c_sn, d.shot_no AS d_sn, {facts},
                   count(*) OVER (PARTITION BY c.shot_no) AS c_deg,
                   count(*) OVER (PARTITION BY d.shot_no) AS d_deg
            FROM {table} c
            JOIN {table} d
              ON c.season_id = %s AND c.match_id = %s
             AND d.season_id = %s AND d.match_id = %s
             AND c.{key} IS NOT NULL AND d.{key} = c.{key}
             AND {agree}
        ), matched_key AS (
            SELECT * FROM same_key_pairs WHERE c_deg = 1 AND d_deg = 1
        )
        UPDATE {table} c SET {fill}
        FROM matched_key m
        WHERE c.season_id = %s AND c.match_id = %s AND c.shot_no = m.c_sn
    """).format(**common, facts=columns(facts, "d"), agree=compatible("c", "d", facts), fill=enrich(facts))

    # Copy a key only if it is absent from the keeper and the natural
    # observation is unique on each side, counting even rows with keys.
    keyed_donor = sql.SQL("""
        WITH c_unkeyed AS (
            SELECT c.shot_no, {keeper} FROM {table} c
            WHERE c.season_id = %s AND c.match_id = %s AND c.{key} IS NULL
              AND NOT EXISTS (
                 SELECT 1 FROM {table} c2
                 WHERE c2.season_id = %s AND c2.match_id = %s AND c2.shot_no <> c.shot_no
                   AND {other_c}
              )
        ), d_keyed AS (
            SELECT d.shot_no, d.{key}, {donor} FROM {table} d
            WHERE d.season_id = %s AND d.match_id = %s AND d.{key} IS NOT NULL
              AND NOT EXISTS (
                 SELECT 1 FROM {table} c2
                 WHERE c2.season_id = %s AND c2.match_id = %s AND c2.{key} = d.{key}
              )
              AND NOT EXISTS (
                 SELECT 1 FROM {table} d2
                 WHERE d2.season_id = %s AND d2.match_id = %s AND d2.shot_no <> d.shot_no
                   AND {other_d}
              )
        ), matched_1to1 AS (
            SELECT cu.shot_no AS c_sn, dk.*
            FROM c_unkeyed cu JOIN d_keyed dk ON {same} AND {agree}
        )
        UPDATE {table} c SET {key} = m.{key}, {enrich_details}
        FROM matched_1to1 m
        WHERE c.season_id = %s AND c.match_id = %s AND c.shot_no = m.c_sn
    """).format(**common, same=exact("cu", "dk", natural), agree=compatible("cu", "dk", details))

    # A keeper already claimed by a compatible keyed shot is unavailable
    # to an unkeyed donor, even when both share the same natural fields.
    unkeyed_donor = sql.SQL("""
        WITH c_unique AS (
            SELECT c.shot_no, {keeper} FROM {table} c
            WHERE c.season_id = %s AND c.match_id = %s
              AND NOT EXISTS (
                 SELECT 1 FROM {table} c2
                 WHERE c2.season_id = %s AND c2.match_id = %s AND c2.shot_no <> c.shot_no
                   AND {other_c}
              )
              AND NOT EXISTS (
                 SELECT 1 FROM {table} dk
                 WHERE dk.season_id = %s AND dk.match_id = %s AND c.{key} IS NOT NULL
                   AND dk.{key} = c.{key} AND {claimed}
              )
        ), d_unkeyed AS (
            SELECT d.shot_no, {donor} FROM {table} d
            WHERE d.season_id = %s AND d.match_id = %s AND d.{key} IS NULL
              AND NOT EXISTS (
                 SELECT 1 FROM {table} d2
                 WHERE d2.season_id = %s AND d2.match_id = %s AND d2.shot_no <> d.shot_no
                   AND {other_d}
              )
        ), matched_rev AS (
            SELECT cu.shot_no AS c_sn, du.*
            FROM c_unique cu JOIN d_unkeyed du ON {same} AND {agree}
        )
        UPDATE {table} c SET {enrich_details}
        FROM matched_rev m
        WHERE c.season_id = %s AND c.match_id = %s AND c.shot_no = m.c_sn
    """).format(**common, claimed=compatible("c", "dk", facts), same=exact("cu", "du", natural),
                agree=compatible("cu", "du", details))

    # Re-read after the fills. Match identical repetitions by occurrence.
    # After each step reserve the keeper rows it consumed, then require
    # degree one on both sides for partial matches among what is left.
    reservations = sql.SQL("""
        WITH base AS (
            SELECT coalesce(max(shot_no), 0) AS max_sn
            FROM {table} WHERE season_id = %s AND match_id = %s
        ), c_rows AS (
            SELECT shot_no, {key}, {fields} FROM {table} WHERE season_id = %s AND match_id = %s
        ), d_rows AS (
            SELECT shot_no, {key}, {fields} FROM {table} WHERE season_id = %s AND match_id = %s
        ), c_k_rn AS (
            SELECT *, row_number() OVER (PARTITION BY {key}, {fields} ORDER BY shot_no) AS rn
            FROM c_rows WHERE {key} IS NOT NULL
        ), d_k_rn AS (
            SELECT *, row_number() OVER (PARTITION BY {key}, {fields} ORDER BY shot_no) AS rn
            FROM d_rows WHERE {key} IS NOT NULL
        ), keyed_exact AS (
            SELECT d.shot_no AS d_sn, c.shot_no AS c_sn
            FROM d_k_rn d JOIN c_k_rn c
              ON c.{key} = d.{key} AND {identical} AND c.rn = d.rn
        ), keyed_partial_edges AS (
            SELECT d.shot_no AS d_sn, c.shot_no AS c_sn,
                   count(*) OVER (PARTITION BY d.shot_no) AS d_deg,
                   count(*) OVER (PARTITION BY c.shot_no) AS c_deg
            FROM d_rows d JOIN c_rows c
              ON d.{key} IS NOT NULL AND c.{key} = d.{key} AND {all_covered}
            WHERE d.shot_no NOT IN (SELECT d_sn FROM keyed_exact)
              AND c.shot_no NOT IN (SELECT c_sn FROM keyed_exact)
        ), keyed_partial AS (
            SELECT d_sn, c_sn FROM keyed_partial_edges WHERE d_deg = 1 AND c_deg = 1
        ), used_c_after_keyed AS (
            SELECT c_sn FROM keyed_exact UNION SELECT c_sn FROM keyed_partial
        ), c_u_rn AS (
            SELECT *, row_number() OVER (PARTITION BY {fields} ORDER BY shot_no) AS rn
            FROM c_rows WHERE shot_no NOT IN (SELECT c_sn FROM used_c_after_keyed)
        ), d_u_rn AS (
            SELECT *, row_number() OVER (PARTITION BY {fields} ORDER BY shot_no) AS rn
            FROM d_rows WHERE {key} IS NULL
        ), unkeyed_exact AS (
            SELECT d.shot_no AS d_sn, c.shot_no AS c_sn
            FROM d_u_rn d JOIN c_u_rn c ON {identical} AND c.rn = d.rn
        ), used_c_after_uexact AS (
            SELECT c_sn FROM used_c_after_keyed UNION SELECT c_sn FROM unkeyed_exact
        ), unkeyed_partial_edges AS (
            SELECT d.shot_no AS d_sn, c.shot_no AS c_sn,
                   count(*) OVER (PARTITION BY d.shot_no) AS d_deg,
                   count(*) OVER (PARTITION BY c.shot_no) AS c_deg
            FROM d_rows d JOIN c_rows c
              ON d.{key} IS NULL AND {same} AND {details_covered}
            WHERE d.shot_no NOT IN (SELECT d_sn FROM unkeyed_exact)
              AND c.shot_no NOT IN (SELECT c_sn FROM used_c_after_uexact)
        ), suppressed_d AS (
            SELECT d_sn FROM keyed_exact
            UNION SELECT d_sn FROM keyed_partial
            UNION SELECT d_sn FROM unkeyed_exact
            UNION SELECT d_sn FROM unkeyed_partial_edges WHERE d_deg = 1 AND c_deg = 1
        ), moved_raw AS (
            SELECT d.shot_no AS old_sn, row_number() OVER (ORDER BY d.shot_no) AS rn, count(*) OVER () AS cnt
            FROM d_rows d WHERE d.shot_no NOT IN (SELECT d_sn FROM suppressed_d)
        ),
    """).format(**common, fields=columns(row_order), identical=exact("c", "d", row_order),
                all_covered=covered(row_order), same=exact("c", "d", natural), details_covered=covered(details))
    return _Passes(same_key, keyed_donor, unkeyed_donor, reservations)


_NATURAL = ("minute", "minute_added", "team_id", "player_id", "x", "y", "outcome")
_DETAILS = ("period", "second", "keeper_id", "xg", "xgot", "is_on_target", "goal_crossed_y", "goal_crossed_z",
            "is_inside_box", "situation", "body_part", "is_blocked", "blocked_x", "blocked_y", "is_own_goal",
            "is_saved_off_line")
SHOTS = _passes("shots", "provider_shot_key", _NATURAL, _DETAILS,
                row_order=_NATURAL + _DETAILS, donor_order=_DETAILS + _NATURAL, timestamp=True)

# Understat projects and sorts xG before the result, but xG can be
# missing on one side and therefore does not identify a shot.
_UNDERSTAT_NATURAL = ("minute", "team_id", "player_id", "x", "y", "result")
_UNDERSTAT_DETAILS = ("xg", "situation", "shot_type", "last_action", "assist_player_name")
_UNDERSTAT_ORDER = ("minute", "team_id", "player_id", "x", "y", "xg", "result", "situation",
                    "shot_type", "last_action", "assist_player_name")
UNDERSTAT_SHOTS = _passes("understat_shots", "understat_shot_id", _UNDERSTAT_NATURAL, _UNDERSTAT_DETAILS,
                          row_order=_UNDERSTAT_ORDER, donor_order=_UNDERSTAT_ORDER)
