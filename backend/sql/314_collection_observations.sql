-- vega:online
SET LOCAL lock_timeout = '3s';

-- One index of the last verified file. Missing keys retain their fingerprint
-- and are revisited when an identity is resolved, even without a new release.
CREATE TABLE ops.action_publications (
    asset_name text NOT NULL,
    match_key text NOT NULL,
    season_id smallint,
    match_id integer,
    action_count integer NOT NULL,
    fingerprint bytea NOT NULL,
    observed_at timestamptz NOT NULL DEFAULT now(),
    pending_players boolean NOT NULL DEFAULT true,
    held boolean NOT NULL DEFAULT false,
    PRIMARY KEY (asset_name, match_key)
);

CREATE TABLE ops.weekly_cycles (
    sunday date PRIMARY KEY CHECK (extract(isodow FROM sunday)=7),
    started_at timestamptz NOT NULL,
    finished_at timestamptz,
    catalogued_at timestamptz,
    retry_at timestamptz,
    problem text,
    attempts integer NOT NULL DEFAULT 0
);
CREATE TABLE ops.weekly_editions (
    sunday date NOT NULL REFERENCES ops.weekly_cycles,
    league text NOT NULL,
    native_label text NOT NULL,
    country text, new_league boolean NOT NULL DEFAULT false,
    withdrawn text[] NOT NULL DEFAULT '{}',
    checked_at timestamptz,
    problem text,
    listed integer NOT NULL DEFAULT 0, linked integer NOT NULL DEFAULT 0,
    created integer NOT NULL DEFAULT 0, corrected integer NOT NULL DEFAULT 0,
    held integer NOT NULL DEFAULT 0, removed integer NOT NULL DEFAULT 0,
    duplicates integer NOT NULL DEFAULT 0,
    PRIMARY KEY (sunday, league, native_label)
);

-- One cursor per match. A restart consumes only the remaining families.
CREATE TABLE ops.weekly_fixtures (
    sunday date NOT NULL,
    league text NOT NULL,
    native_label text NOT NULL,
    match_key text NOT NULL,
    match_id integer,
    season_id smallint,
    priority smallint NOT NULL DEFAULT 0,
    remaining text[] NOT NULL DEFAULT '{}',
    expected smallint NOT NULL DEFAULT 0,
    checked smallint NOT NULL DEFAULT 0,
    unavailable smallint NOT NULL DEFAULT 0,
    empty_answers smallint NOT NULL DEFAULT 0,
    written smallint NOT NULL DEFAULT 0,
    protected smallint NOT NULL DEFAULT 0,
    retained smallint NOT NULL DEFAULT 0,
    conflicts smallint NOT NULL DEFAULT 0,
    problem text,
    PRIMARY KEY(sunday,league,native_label,match_key),
    FOREIGN KEY(sunday,league,native_label) REFERENCES ops.weekly_editions
);
CREATE INDEX weekly_fixtures_open ON ops.weekly_fixtures(sunday,priority,league,native_label,match_key)
    WHERE cardinality(remaining)>0;

-- Only the most recent receipt and last trustworthy fingerprint, never response bodies.
CREATE TABLE ops.match_observations (
    match_id integer NOT NULL, provider core.provider NOT NULL,
    family ops.fetch_family NOT NULL, provider_key text NOT NULL,
    checked_at timestamptz NOT NULL, fingerprint bytea,
    outcome text NOT NULL, good_at timestamptz,
    PRIMARY KEY(match_id,provider,family)
);
CREATE TABLE ops.stat_observations (
    match_id integer NOT NULL, family ops.fetch_family NOT NULL,
    team_id integer NOT NULL, player_id integer NOT NULL, period core.period NOT NULL,
    provider core.provider NOT NULL,
    fields text[] NOT NULL, measurements double precision[] NOT NULL,
    observed_at timestamptz NOT NULL,
    PRIMARY KEY(match_id,family,team_id,player_id,period,provider),
    CHECK (cardinality(fields) = cardinality(measurements))
);

-- Keep the existing contract. A trace must have the same valid club, clock
-- and outcome on the season and the match page.
CREATE OR REPLACE VIEW api.player_passes AS
SELECT a.season_id, a.player_id AS player_key, a.match_id AS match_key, m.match_date AS day, a.ordinal,
       a.period_code, a.minute, a.x, a.y, a.end_x, a.end_y, a.outcome_code, a.qualifiers AS flags
FROM core.match_actions a
JOIN core.matches m ON m.id = a.match_id AND m.season_id = a.season_id
WHERE a.type_code = 1 AND m.status = 'finished' AND m.archive_key IS NULL
  AND a.team_id IN (m.home_team_id, m.away_team_id) AND a.player_id IS NOT NULL
  AND a.period_code BETWEEN 1 AND 4 AND a.minute >= 0 AND a.second BETWEEN 0 AND 59
  AND a.outcome_code IN (0,1) AND a.x BETWEEN 0 AND 100 AND a.y BETWEEN 0 AND 100
  AND a.end_x BETWEEN 0 AND 100 AND a.end_y BETWEEN 0 AND 100;

-- Match the event stream used by the match page. An unknown player or
-- interruption must block the previous pass, even if a later touch fits.
CREATE OR REPLACE VIEW agg.opta_pass_links_live AS
SELECT season_id, match_id, team_id, player_id AS from_player_id,
       receiver AS to_player_id, count(*)::integer AS passes
FROM (
  SELECT a.season_id,a.match_id,a.team_id,a.player_id,a.type_code,a.outcome_code,
         a.minute,a.second,a.x,a.y,a.end_x,a.end_y,
         lead(a.player_id) OVER w AS receiver, lead(a.team_id) OVER w AS next_team,
         lead(a.type_code) OVER w AS next_type, lead(a.minute) OVER w AS next_minute,
         lead(a.second) OVER w AS next_second, lead(a.x) OVER w AS next_x, lead(a.y) OVER w AS next_y,
         lead(a.qualifiers) OVER w AS next_flags
  FROM core.match_actions a
  WHERE a.period_code BETWEEN 1 AND 4 AND a.type_code IN (1,2,3,4,5,6,7,8,10,11,12,13,14,15,16,30,32,49,50,74)
  WINDOW w AS (PARTITION BY a.season_id,a.match_id,a.period_code ORDER BY a.minute,a.second,a.ordinal)
) steps
WHERE type_code=1 AND outcome_code=1 AND team_id=next_team AND player_id<>receiver
  AND next_type NOT IN (4,5,6,30,32,74)
  AND NOT (next_type=1 AND CASE WHEN next_flags IS JSON OBJECT
           THEN next_flags::jsonb ?| ARRAY['5','6','107','124'] ELSE false END)
  AND minute>=0 AND second BETWEEN 0 AND 59 AND next_second BETWEEN 0 AND 59
  AND (next_minute::integer-minute)*60+next_second-second BETWEEN 0 AND 6
  AND x BETWEEN 0 AND 100 AND y BETWEEN 0 AND 100
  AND end_x BETWEEN 0 AND 100 AND end_y BETWEEN 0 AND 100
  AND next_x BETWEEN 0 AND 100 AND next_y BETWEEN 0 AND 100
  AND power((next_x::double precision-end_x)*1.05,2)+power((next_y::double precision-end_y)*0.68,2)<=100
GROUP BY season_id,match_id,team_id,player_id,receiver;

-- Old cached estimates stay readable while recalculation catches up.
-- Only this version transition needs a queue. Later writes have a trigger.
CREATE TABLE agg.pass_link_rechecks (
    season_id smallint NOT NULL, match_id integer NOT NULL,
    PRIMARY KEY (season_id,match_id)
);
-- All new match references use the same tombstone guard as provider_games.
-- This also covers a delayed response arriving after archive cleanup commits.
CREATE INDEX action_publications_match ON ops.action_publications(match_id) WHERE match_id IS NOT NULL;
CREATE INDEX weekly_fixtures_match ON ops.weekly_fixtures(match_id) WHERE match_id IS NOT NULL;
CREATE TRIGGER archive_removed_match_id BEFORE INSERT OR UPDATE OF match_id ON ops.action_publications FOR EACH ROW
WHEN (NEW.match_id IS NOT NULL) EXECUTE FUNCTION ops.reject_removed_archive_reference('match', 'match_id');
CREATE TRIGGER archive_removed_match_id BEFORE INSERT OR UPDATE OF match_id ON ops.weekly_fixtures FOR EACH ROW
WHEN (NEW.match_id IS NOT NULL) EXECUTE FUNCTION ops.reject_removed_archive_reference('match', 'match_id');
CREATE TRIGGER archive_removed_match_id BEFORE INSERT OR UPDATE OF match_id ON ops.match_observations FOR EACH ROW
EXECUTE FUNCTION ops.reject_removed_archive_reference('match', 'match_id');
CREATE TRIGGER archive_removed_match_id BEFORE INSERT OR UPDATE OF match_id ON ops.stat_observations FOR EACH ROW
EXECUTE FUNCTION ops.reject_removed_archive_reference('match', 'match_id');
CREATE TRIGGER archive_removed_match_id BEFORE INSERT OR UPDATE OF match_id ON agg.pass_link_rechecks FOR EACH ROW
EXECUTE FUNCTION ops.reject_removed_archive_reference('match', 'match_id');

INSERT INTO agg.pass_link_rechecks(season_id,match_id)
SELECT season_id,match_id FROM agg.opta_pass_links WHERE teams IS NOT NULL;
GRANT SELECT, DELETE, UPDATE ON agg.pass_link_rechecks TO vega_calc;

-- Receipt of a response is not proof that both clubs have data. Check
-- actual published rows for the chart, the two halves and both networks.
-- This is shared by the weekly report and the public match summary.
CREATE VIEW ops.match_publication_gaps AS
SELECT c.season_id,c.match_id,
   ((c.momentum='ok' AND
     (SELECT true FROM core.match_momentum p
         WHERE p.season_id=c.season_id AND p.match_id=c.match_id LIMIT 1) IS NULL)
    OR (c.team_stats='ok' AND
     (SELECT count(*) FROM core.team_match_stats s
         WHERE s.season_id=c.season_id AND s.match_id=c.match_id
           AND s.period IN ('first_half','second_half')
           AND (s.passes IS NOT NULL OR s.total_shots IS NOT NULL OR s.xg IS NOT NULL)) < 4)
    OR (c.network='ok' AND net.teams < 2)) AS partial,
   (c.network='ok' AND net.teams > 0) AS has_network
FROM core.match_coverage c
CROSS JOIN LATERAL (
    SELECT count(DISTINCT e.team_id) AS teams
    FROM core.pass_network_edges e
    JOIN core.pass_network_teams t USING (season_id,match_id,team_id)
    WHERE c.network='ok' AND e.season_id=c.season_id AND e.match_id=c.match_id
      AND e.passes>0 AND e.from_player_id<>e.to_player_id
) net;

-- A successful but empty response has no displayable content. Never
-- discount a real row from the other source or expose a failed request.
CREATE VIEW api.match_publication_gaps AS
SELECT g.*,
    ARRAY(SELECT d.family::text FROM ops.missing_match_data d
          WHERE d.match_id=g.match_id AND d.reason='empty' AND d.next_request_at IS NULL
            AND CASE d.family
              WHEN 'events' THEN (SELECT true FROM core.match_events p
                 WHERE p.season_id=g.season_id AND p.match_id=g.match_id LIMIT 1) IS NULL
              WHEN 'shots' THEN (SELECT true FROM core.shots p
                 WHERE p.season_id=g.season_id AND p.match_id=g.match_id LIMIT 1) IS NULL
              WHEN 'lineups' THEN (SELECT true FROM core.lineup_players p
                 WHERE p.season_id=g.season_id AND p.match_id=g.match_id LIMIT 1) IS NULL
              WHEN 'player_stats' THEN (SELECT true FROM core.player_match_stats p
                 WHERE p.season_id=g.season_id AND p.match_id=g.match_id LIMIT 1) IS NULL
              WHEN 'team_stats' THEN (SELECT true FROM core.team_match_stats p
                 WHERE p.season_id=g.season_id AND p.match_id=g.match_id LIMIT 1) IS NULL
              WHEN 'player_halves' THEN (SELECT true FROM core.player_match_half_stats p
                 WHERE p.season_id=g.season_id AND p.match_id=g.match_id LIMIT 1) IS NULL
              WHEN 'advanced' THEN (SELECT true FROM core.team_match_advanced p
                 WHERE p.season_id=g.season_id AND p.match_id=g.match_id LIMIT 1) IS NULL
              WHEN 'advanced_players' THEN (SELECT true FROM core.player_match_advanced p
                 WHERE p.season_id=g.season_id AND p.match_id=g.match_id LIMIT 1) IS NULL
              WHEN 'network' THEN NOT g.has_network
              WHEN 'heatmaps' THEN (SELECT true FROM core.team_heatmaps p
                 WHERE p.season_id=g.season_id AND p.match_id=g.match_id LIMIT 1) IS NULL
              WHEN 'momentum' THEN (SELECT true FROM core.match_momentum p
                 WHERE p.season_id=g.season_id AND p.match_id=g.match_id LIMIT 1) IS NULL
              ELSE false END) AS empty_families
FROM ops.match_publication_gaps g;
