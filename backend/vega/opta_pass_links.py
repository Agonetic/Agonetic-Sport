"""The stored pass links of Opta matches (sql/255), filled a few matches at a time from their actions."""

import psycopg


def drain(conn, *, limit=32):
    """Fill the newest stale matches. A failure leaves them stale, read from their actions, and never stops the worker."""
    try:
        with conn.transaction():
            conn.execute("SET LOCAL statement_timeout='5s'")
            # First finish stale matches, including the live collector's edits.
            # Only invalidate a bounded batch of legacy estimates, and replace
            # them in this same transaction. Old deployments lack this queue.
            filled=conn.execute("SELECT agg.refresh_opta_pass_links(%s)", (limit,)).fetchone()[0]
            if filled or not conn.execute("SELECT to_regclass('agg.pass_link_rechecks')").fetchone()[0]:
                return filled
            conn.execute("""
                WITH picked AS (
                    SELECT season_id,match_id FROM agg.pass_link_rechecks
                    ORDER BY season_id DESC,match_id DESC LIMIT %s FOR UPDATE SKIP LOCKED
                ), due AS (
                    DELETE FROM agg.pass_link_rechecks r USING picked p
                    WHERE (r.season_id,r.match_id)=(p.season_id,p.match_id)
                    RETURNING r.season_id,r.match_id
                )
                UPDATE agg.opta_pass_links k SET (teams,passers,receivers,passes,sides,members,received)
                   = (NULL,NULL,NULL,NULL,NULL,NULL,NULL)
                FROM due d WHERE k.season_id=d.season_id AND k.match_id=d.match_id AND k.teams IS NOT NULL""", (limit,))
            return conn.execute("SELECT agg.refresh_opta_pass_links(%s)", (limit,)).fetchone()[0]
    except psycopg.Error as error:
        print(f"opta_pass_links error={type(error).__name__}", flush=True)
        return 0
