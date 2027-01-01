-- The calculator bisects tied quantiles using Python doubles. Store the role
-- and competition scales and the quantiles at that same precision.
SET LOCAL lock_timeout = '3s';

-- Preserve the values the worker already reads via PostgreSQL's text protocol.
-- Casting real directly would expose extra digits of the old binary approximation.
SET LOCAL extra_float_digits = 1;
ALTER TABLE agg.match_grade_roles
  ALTER COLUMN mean TYPE double precision USING mean::text::double precision,
  ALTER COLUMN spread TYPE double precision USING spread::text::double precision;
ALTER TABLE agg.match_grade_spreads
  ALTER COLUMN spread TYPE double precision USING spread::text::double precision;
ALTER TABLE agg.match_grade_quantiles
  ALTER COLUMN value TYPE double precision USING value::text::double precision;
