-- vega:online
-- The players' pages of the season in progress, kept ready (docs/audits/2026-12-30/FAILURE_MODES_PLAYER_PAGE.md): one row a
-- player, written by the calculator (backend/vega/player_pages.py), read by GET /api/players/{id}/page through its view.
-- Until now a player's page read eight to ten addresses, 0.8 to 2 s of the read API in all, each asked by itself.
-- Additive: one table and two views, nothing existing is touched.
SET LOCAL lock_timeout = '3s';

CREATE TABLE agg.player_pages (
  -- Without a foreign key, which would lock core.players: the page of a player merged or removed is given to nobody (the view).
  player_id integer NOT NULL,
  season_id smallint NOT NULL,
  -- The player as the site names him: what the read API is asked.
  id text NOT NULL CHECK (id ~ '^p_([A-Za-z0-9]{6}|v\d{7})$'),
  -- The answer's shape (backend/api/src/routes/player-page.mjs, PLAYER_PAGE_FORM): the API serves its own only.
  form text NOT NULL CHECK (form ~ '^[a-z0-9.-]{1,32}$'),
  -- What the answer is made from, just before it was read (agg.player_page_marks). The view gives the row while they are the same.
  marks text NOT NULL CHECK (marks ~ '^[a-f0-9]{32}$'),
  -- SHA-256 of the answer: its ETag.
  digest text NOT NULL CHECK (digest ~ '^[a-f0-9]{64}$'),
  -- When it was read, by the read API's clock.
  read_at timestamptz NOT NULL,
  -- The answer, gzipped: a tenth of its size, and the base has nothing to compress nor to open.
  body bytea NOT NULL CHECK (octet_length(body) <= 262144),
  PRIMARY KEY (season_id, player_id),
  UNIQUE (id, season_id)
);
ALTER TABLE agg.player_pages ALTER COLUMN body SET STORAGE EXTERNAL;
GRANT SELECT, INSERT, UPDATE, DELETE ON agg.player_pages TO vega_calc;

-- What a player's page is made from, in one line a player and season. Where the API reads a view of a few rows, the rows
-- themselves; for his season's matches, their versions and his grades. Read by index, a player at a time (a millisecond): never
-- the whole view. The API's view below and the keeper read this one definition: they cannot disagree.
-- What no mark tells (a club's name or crest in his matches, a correction to a season before) is read again within a day.
CREATE VIEW agg.player_page_marks AS
SELECT p.id AS player_id, s.id AS season_id, api.public_id('player', p.id) AS id,
  md5(concat_ws('|',
    (SELECT f::text FROM api.player_profiles f WHERE f.player_id = p.id),
    '#honours', (SELECT h::text FROM api.player_honours h WHERE h.player_id = p.id),
    '#values', (SELECT string_agg(w::text, ',' ORDER BY w.valued_at) FROM api.player_market_values w WHERE w.player_id = p.id),
    '#absences', EXISTS (SELECT 1 FROM api.player_injury_reads r WHERE r.player_key = p.id),
      (SELECT string_agg(i::text, ',' ORDER BY i.start_date, i.label, i::text) FROM api.player_injuries i WHERE i.player_key = p.id),
      (SELECT string_agg(b::text, ',' ORDER BY b.start_date, b.label, b::text) FROM api.player_suspensions b WHERE b.player_key = p.id),
    '#level', (SELECT l::text FROM api.player_levels l WHERE l.season_id = s.id AND l.player_key = p.id),
      (SELECT string_agg(o::text, ',' ORDER BY o.position) FROM api.player_level_positions o WHERE o.season_id = s.id AND o.player_key = p.id),
      (SELECT k::text FROM api.player_breakouts k WHERE k.season_id = s.id AND k.player_key = p.id),
      (SELECT q.version || q.computed_at::text FROM agg.breakout_runs q WHERE q.season_id = s.id),
    '#version', (SELECT v.version FROM ops.resource_versions v WHERE v.resource_kind = 'player' AND v.resource_id = p.id),
    -- match_zeros: which blanks of a match are zeros.
    '#games', (SELECT concat_ws(':', count(*), sum(m.revision), sum(v.version), sum(m.id), sum(g.z), sum(g.minutes), sum(hashtext(blanks::text)))
       FROM (SELECT a.match_id FROM core.player_match_stats a WHERE a.player_id = p.id AND a.season_id = s.id
             UNION SELECT u.match_id FROM core.lineup_players u WHERE u.player_id = p.id AND u.season_id = s.id) own
       JOIN core.matches m ON m.id = own.match_id
       LEFT JOIN ops.resource_versions v ON v.resource_kind = 'match' AND v.resource_id = m.id
       LEFT JOIN agg.player_match_grades g ON g.season_id = s.id AND g.match_id = m.id AND g.player_id = p.id
       LEFT JOIN agg.match_zeros blanks ON blanks.season_id = s.id AND blanks.match_id = m.id),
    -- His clubs' matches, his or not, played or to come: his playing time counts them, and the next ones are shown.
    '#clubs', (SELECT concat_ws(':', count(*), sum(m.id), sum(m.revision), sum(v.version))
       FROM (SELECT ARRAY(SELECT DISTINCT a.team_id FROM core.player_match_stats a WHERE a.player_id = p.id AND a.season_id = s.id) AS ids) his
       JOIN core.matches m ON m.season_id = s.id AND (m.home_team_id = ANY(his.ids) OR m.away_team_id = ANY(his.ids))
       LEFT JOIN ops.resource_versions v ON v.resource_kind = 'match' AND v.resource_id = m.id),
    '#seasons', (SELECT concat_ws(':', count(*), sum(e.match_id)) FROM (SELECT a.match_id FROM core.player_match_stats a WHERE a.player_id = p.id
       UNION ALL SELECT u.match_id FROM core.lineup_players u WHERE u.player_id = p.id) e)
  )) AS marks
FROM core.players p CROSS JOIN core.seasons s
WHERE p.merged_into IS NULL;
GRANT SELECT ON agg.player_page_marks TO vega_calc;

CREATE VIEW api.player_pages AS
SELECT p.id, s.label AS season, p.form, p.digest, p.read_at, p.body
FROM agg.player_pages p
JOIN core.seasons s ON s.id = p.season_id
JOIN agg.player_page_marks k ON k.player_id = p.player_id AND k.season_id = p.season_id AND k.id = p.id AND k.marks = p.marks;
GRANT SELECT ON api.player_pages TO vega_read;
