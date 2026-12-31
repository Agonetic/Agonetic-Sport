-- vega:online
-- Calculator and collector commit independently. Keep the actual dropped
-- slots with the calculator write until the collector files their reviews.
SET LOCAL lock_timeout = '3s';

CREATE TABLE ops.player_round_displacements (
  snapshot text NOT NULL CHECK (snapshot IN ('round_teams', 'round_season_race')),
  competition_season_id integer NOT NULL,
  round_key text NOT NULL,
  canonical_id integer NOT NULL,
  displaced_id integer NOT NULL,
  ordinal smallint NOT NULL,
  PRIMARY KEY (snapshot, competition_season_id, round_key, canonical_id, displaced_id, ordinal)
);
CREATE TRIGGER archive_removed_competition_season_id
  BEFORE INSERT OR UPDATE OF competition_season_id ON ops.player_round_displacements
  FOR EACH ROW EXECUTE FUNCTION ops.reject_removed_archive_reference('edition', 'competition_season_id');

REVOKE ALL ON ops.player_round_displacements FROM vega_collect;
GRANT SELECT, DELETE ON ops.player_round_displacements TO vega_collect;
GRANT INSERT ON ops.player_round_displacements TO vega_calc;
