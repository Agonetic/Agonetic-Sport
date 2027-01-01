-- Match indexes compare the contribution with tied quantiles. Both need the precision
-- used by the calculator. Preserve the values its text reader sees in older snapshots.
SET LOCAL lock_timeout = '3s';
SET LOCAL extra_float_digits = 1;

ALTER TABLE agg.match_grade_roles
  ALTER COLUMN mean TYPE double precision USING mean::text::double precision,
  ALTER COLUMN spread TYPE double precision USING spread::text::double precision;
ALTER TABLE agg.match_grade_spreads
  ALTER COLUMN spread TYPE double precision USING spread::text::double precision;
ALTER TABLE agg.match_grade_quantiles
  ALTER COLUMN value TYPE double precision USING value::text::double precision;
