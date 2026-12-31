-- vega:brief-lock
SET LOCAL lock_timeout = '3s';

-- One existing result can belong to both the archive and the club calendar.
-- The primary key prevents a second league from claiming it. Keep the two
-- original sides as witnesses: a local spelling decision never merges clubs.
CREATE TABLE core.league_match_links (
  match_id integer PRIMARY KEY,
  season_id smallint NOT NULL,
  competition_season_id integer NOT NULL,
  archive_season_id integer NOT NULL,
  -- A club merge follows every foreign key to teams. These are immutable
  -- witnesses instead. A missing or merged side invalidates the read.
  home_team_id integer NOT NULL,
  away_team_id integer NOT NULL,
  source_home integer NOT NULL,
  source_away integer NOT NULL,
  match_date date NOT NULL,
  home_score smallint NOT NULL,
  away_score smallint NOT NULL,
  status core.match_status NOT NULL CHECK (status IN ('finished','awarded')),
  CHECK (home_team_id <> away_team_id AND competition_season_id <> archive_season_id),
  FOREIGN KEY (match_id, season_id) REFERENCES core.matches(id, season_id) ON DELETE CASCADE,
  FOREIGN KEY (competition_season_id, season_id) REFERENCES core.competition_seasons(id, season_id),
  FOREIGN KEY (archive_season_id, season_id) REFERENCES core.competition_seasons(id, season_id)
);
CREATE INDEX league_links_edition ON core.league_match_links(competition_season_id, match_date);
REVOKE ALL ON core.league_match_links FROM vega_collect;
GRANT SELECT, INSERT ON core.league_match_links TO vega_collect;

-- An archive deletion cascades here before the original edition is removed.
-- Use the same statement-level invalidation as ordinary league matches.
CREATE TRIGGER league_match_links_del AFTER DELETE ON core.league_match_links
  REFERENCING OLD TABLE AS old_rows FOR EACH STATEMENT EXECUTE FUNCTION ops.matches_dirty_editions_del();
