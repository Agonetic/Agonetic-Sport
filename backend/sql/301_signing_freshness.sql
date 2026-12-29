-- vega:online
-- Use the established full-list fallback until the calculator has caught up.
SET LOCAL lock_timeout = '3s';
CREATE OR REPLACE VIEW api.signing_models AS
SELECT m.id, m.version, m.as_of::text AS as_of, m.fitted_at, m.arrivals, m.priced,
       CASE WHEN EXISTS (SELECT FROM ops.signing_idea_changes) THEN m.payload - 'ideas' ELSE m.payload END AS payload
FROM agg.signing_models m;
