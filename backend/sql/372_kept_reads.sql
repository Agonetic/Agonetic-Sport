-- vega:online
-- A crowd on the players' and the clubs' pages (docs/audits/2027-01-01/FAILURE_MODES_KEPT_READS.md). On 1 January 2027, 4,100
-- visitors in ten seconds held the base at 28 to 32 statements on two processors for 16 seconds: 40 % of the players' pages and
-- 27 % of the clubs' opened with a hole. Three things are read ready here instead of worked out at each visit:
--   a player's page (316), without comparing what it is made from: the calculator compares, in turns, and says which moved;
--   a club's season, which its page opens with; the players of one position in the clubs of its level, which a player's page ranks him among.
-- Additive: three tables and three views, nothing existing is read otherwise.
SET LOCAL lock_timeout = '3s';

-- The players' pages made from what has moved since, and when the calculator saw it. No row: it is the same. Beside agg.player_pages, whose
-- rows a visitor reads meanwhile: a page that moves does not write its row again.
CREATE TABLE agg.player_pages_moved (
  season_id smallint NOT NULL,
  player_id integer NOT NULL,
  moved_at timestamptz NOT NULL,
  PRIMARY KEY (season_id, player_id)
);
GRANT SELECT, INSERT, DELETE ON agg.player_pages_moved TO vega_calc;

-- When the last whole turn of comparisons began: every kept answer of this kind was compared since.
CREATE TABLE agg.kept_turns (
  kind text PRIMARY KEY CHECK (kind IN ('player', 'club')),
  began_at timestamptz NOT NULL
);
GRANT SELECT, INSERT, UPDATE ON agg.kept_turns TO vega_calc;

CREATE TABLE agg.kept_reads (
  -- SHA-256 of the address, as the site writes it (backend/api/src/routes/kept-reads.mjs).
  key text PRIMARY KEY CHECK (key ~ '^[a-f0-9]{64}$'),
  kind text NOT NULL CHECK (kind IN ('club', 'peers')),
  -- The answer's shape (KEPT_READ_FORM): the API serves its own only.
  form text NOT NULL CHECK (form ~ '^[a-z0-9.-]{1,32}$'),
  -- What a club's season is made from, just before it was read (agg.club_season_marks); empty for a list, read again on time alone.
  marks text NOT NULL CHECK (marks ~ '^([a-f0-9]{32})?$'),
  digest text NOT NULL CHECK (digest ~ '^[a-f0-9]{64}$'),
  -- When it was read, by the read API's clock.
  read_at timestamptz NOT NULL,
  moved_at timestamptz,
  -- The answer, gzipped.
  body bytea NOT NULL CHECK (octet_length(body) <= 524288)
);
ALTER TABLE agg.kept_reads ALTER COLUMN body SET STORAGE EXTERNAL;
GRANT SELECT, INSERT, UPDATE, DELETE ON agg.kept_reads TO vega_calc;

-- What a club's season is made from, in one line: its matches, their versions, and the forecasts of those not over. What no mark tells
-- (an opponent's name or crest) is read again within some hours.
CREATE VIEW agg.club_season_marks AS
SELECT t.id AS team_id, s.id AS season_id,
  md5(concat_ws('|', t.name, t.crest_asset_id,
    (SELECT concat_ws(':', count(*), sum(m.id), sum(m.revision), sum(v.version),
              sum(hashtext(concat_ws(':', m.id, f.home_win, f.draw, f.away_win, f.home_goals, f.away_goals, l.home_win, l.draw, l.away_win, l.home_goals, l.away_goals))))
       FROM core.matches m
       LEFT JOIN ops.resource_versions v ON v.resource_kind = 'match' AND v.resource_id = m.id
       LEFT JOIN agg.match_forecasts f ON f.match_id = m.id AND m.status <> 'finished'
       LEFT JOIN agg.match_lineup_forecasts l ON l.match_id = m.id AND m.status <> 'finished'
      WHERE m.season_id = s.id AND (m.home_team_id = t.id OR m.away_team_id = t.id)))) AS marks
FROM core.teams t CROSS JOIN core.seasons s;
GRANT SELECT ON agg.club_season_marks TO vega_calc;

-- The players' pages as api.player_pages, without working their marks out: whether they still are the player's is for whoever reads to say.
CREATE VIEW api.player_pages_kept AS
SELECT p.id, s.label AS season, p.form, p.digest, p.read_at, m.moved_at, t.began_at AS compared_at, p.body
FROM agg.player_pages p
JOIN core.seasons s ON s.id = p.season_id
LEFT JOIN agg.player_pages_moved m ON m.season_id = p.season_id AND m.player_id = p.player_id
LEFT JOIN agg.kept_turns t ON t.kind = 'player';
GRANT SELECT ON api.player_pages_kept TO vega_read;

CREATE VIEW api.kept_reads AS
SELECT r.key, r.kind, r.form, r.digest, r.read_at, r.moved_at, t.began_at AS compared_at, r.body
FROM agg.kept_reads r
LEFT JOIN agg.kept_turns t ON t.kind = r.kind;
GRANT SELECT ON api.kept_reads TO vega_read;
