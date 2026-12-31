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
REVOKE ALL ON ops.player_round_displacements FROM vega_collect;
GRANT SELECT, DELETE ON ops.player_round_displacements TO vega_collect;
GRANT INSERT ON ops.player_round_displacements TO vega_calc;
