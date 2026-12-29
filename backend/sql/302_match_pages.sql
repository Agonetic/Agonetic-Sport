-- vega:online
-- The pages of the finished matches, kept ready (docs/audits/2026-12-29/FAILURE_MODES_MATCH_PAGE.md, sections C to E): one row
-- a match, written by the calculator (backend/vega/match_pages.py) when the match's data arrive or change, read by
-- GET /api/matches/{id}/page through its view. Until now each visitor's page read thirteen addresses, 0.6 s of the base in all.
-- Additive: one table and its view, nothing existing is touched.
SET LOCAL lock_timeout = '3s';

CREATE TABLE agg.match_pages (
  match_id integer PRIMARY KEY,
  -- The match as the site names it (api.match_detail_fixtures.id): what the read API is asked.
  id text NOT NULL UNIQUE CHECK (id ~ '^m_([A-Za-z0-9]{6}|v\d{7})$'),
  -- The answer's shape (backend/api/src/routes/match-page.mjs, MATCH_PAGE_FORM): the API serves its own only.
  form text NOT NULL CHECK (form ~ '^[a-z0-9.-]{1,32}$'),
  -- The match as it was just before the page was read: its revision (core.matches) and its version (ops.resource_versions, 0
  -- without a row). The view gives the row while both are the match's own.
  revision integer NOT NULL,
  version bigint NOT NULL,
  -- What else the page shows and those two do not count (names, photos, grades, own xG, videos): match_pages.py, STAMPS.
  stamp text NOT NULL CHECK (stamp ~ '^[a-f0-9]{32}$'),
  -- SHA-256 of the answer: its ETag.
  digest text NOT NULL CHECK (digest ~ '^[a-f0-9]{64}$'),
  -- When it was read, by the read API's clock.
  read_at timestamptz NOT NULL,
  -- The answer, gzipped: a tenth of its size, and the base has nothing to compress nor to open.
  body bytea NOT NULL CHECK (octet_length(body) <= 524288)
);
ALTER TABLE agg.match_pages ALTER COLUMN body SET STORAGE EXTERNAL;
GRANT SELECT, INSERT, UPDATE, DELETE ON agg.match_pages TO vega_calc;

-- match_id without a foreign key, which would lock core.matches: a match removed by a reviewed plan is refused
-- (141_archive_removal_guards.sql).
CREATE TRIGGER archive_removed_match_id BEFORE INSERT OR UPDATE OF match_id ON agg.match_pages FOR EACH ROW
  WHEN (NEW.match_id IS NOT NULL) EXECUTE FUNCTION ops.reject_removed_archive_reference('match', 'match_id');

CREATE VIEW api.match_pages AS
SELECT p.id, p.form, p.digest, p.read_at, p.body, m.kickoff_at, m.match_date AS day
FROM agg.match_pages p
JOIN core.matches m ON m.id = p.match_id AND m.status = 'finished' AND m.revision = p.revision
LEFT JOIN ops.resource_versions v ON v.resource_kind = 'match' AND v.resource_id = p.match_id
WHERE coalesce(v.version, 0) = p.version;
GRANT SELECT ON api.match_pages TO vega_read;
