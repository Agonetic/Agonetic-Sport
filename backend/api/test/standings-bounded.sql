-- A base wide enough for the plan of /api/standings to matter (standings-bounded.test.mjs): 120 leagues of 12 seasons with their official
-- table and Agonetic's own, and one league of 40 seasons, « l_v0004000 », of 380 matches each. Synthetic; the disposable test database only.
BEGIN;
SET LOCAL session_replication_role = replica;
INSERT INTO core.seasons(id,label) SELECT y,y||'/'||(y+1) FROM generate_series(1986,2027) y ON CONFLICT DO NOTHING;
INSERT INTO core.competitions(id,name,kind) SELECT 4000+c,'Wide league '||c,'league' FROM generate_series(0,120) c;
INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label,is_current)
SELECT 400000+c*100+s,4000+c,2026-s,(2026-s)||' Wide',s=0 FROM generate_series(1,120) c,generate_series(0,11) s
UNION ALL SELECT 400000+s,4000,2026-s,(2026-s)||' Wide',s=0 FROM generate_series(0,39) s;
INSERT INTO core.teams(id,name) SELECT 400000+t,'Wide club '||t FROM generate_series(1,8000) t;
INSERT INTO core.provider_ids(entity_type,provider,entity_id,provider_key) SELECT 'team','pitchapi',id,'t_w'||id FROM core.teams WHERE id>400000;
-- Every pair once in the 120 leagues, home and away in the long one; the scores follow from the clubs, so the tables below agree with them.
INSERT INTO core.matches(competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date,kickoff_at,first_finished_at)
SELECT e.id,e.season_id,'opta','finished',400000+(e.competition_id-4000)*20+h,400000+(e.competition_id-4000)*20+a,(a>h)::int*2,(h>a)::int,d,d+time '18:00',d+time '20:00'
FROM core.competition_seasons e,generate_series(1,20) h,generate_series(1,20) a,LATERAL (SELECT make_date(e.season_id,8,1)+(h*7+a*11)%270 AS d) q
WHERE e.id>=400000 AND h<>a AND (e.competition_id=4000 OR (h<a AND (h+a+e.id)%2=0))
ORDER BY d;
ANALYZE core.matches;
INSERT INTO agg.standings(competition_season_id,team_id,position,played,won,drawn,lost,goals_for,goals_against,points,updated_at)
SELECT c.id,r.team_id,row_number() OVER (PARTITION BY c.id ORDER BY r.results[2] DESC,r.team_id),r.results[1],r.results[2],r.results[3],r.results[4],r.results[5],r.results[6],
  r.results[2]*3+r.results[3],'2026-12-01T00:00Z'
FROM core.competition_seasons c CROSS JOIN LATERAL core.table_results(c.id) r WHERE c.id>=400000;
INSERT INTO core.standings_official(competition_season_id,team_id,position,played,won,drawn,lost,goals_for,goals_against,points,source,as_of,basis)
SELECT a.competition_season_id,a.team_id,a.position,a.played,a.won,a.drawn,a.lost,a.goals_for,a.goals_against,a.points,'sportscore','2026-12-01T00:00Z',
  ARRAY[a.played,a.won,a.drawn,a.lost,a.goals_for,a.goals_against]::smallint[]
FROM agg.standings a WHERE a.competition_season_id>=400000;
SET LOCAL session_replication_role = origin;
INSERT INTO core.provider_ids(entity_type,provider,entity_id,provider_key) SELECT 'match','pitchapi',id,'m_w'||id FROM core.matches WHERE competition_season_id>=400000;
COMMIT;
ANALYZE;
SELECT ops.refresh_editions();
VACUUM ANALYZE;
