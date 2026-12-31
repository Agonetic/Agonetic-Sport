-- The country withdrawal also applies to historical roster evidence.
-- Keep the digest of each original file, with counts for the retained rows
-- just as a fresh import of that same verified asset would record them.
SET LOCAL lock_timeout = '3s';
SELECT pg_advisory_xact_lock(hashtextextended('vega_native_squads', 0));

CREATE TEMP TABLE withdrawn_squad_dates ON COMMIT DROP AS
WITH removed AS (
    DELETE FROM ops.native_squad_memberships
    WHERE league IN ('Allsvenskan', 'Svenska_Cupen', 'Cyprus_First', 'Kazakhstan_Premier',
                     'Slovenian_Liga', 'Slovenian_Cup', 'J1_League', 'K_League_1')
    RETURNING observed_at
)
SELECT DISTINCT observed_at FROM removed;

DELETE FROM ops.native_squad_snapshots s
USING withdrawn_squad_dates w
WHERE s.observed_at = w.observed_at
  AND NOT EXISTS (SELECT 1 FROM ops.native_squad_memberships m WHERE m.observed_at=s.observed_at);

UPDATE ops.native_squad_snapshots s
SET memberships = retained.memberships, clubs = retained.clubs
FROM (
    SELECT observed_at, count(*) AS memberships, count(DISTINCT club_key) AS clubs
    FROM ops.native_squad_memberships JOIN withdrawn_squad_dates USING (observed_at)
    GROUP BY observed_at
) retained
WHERE s.observed_at = retained.observed_at;
