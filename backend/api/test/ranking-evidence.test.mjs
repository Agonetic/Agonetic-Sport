// The seeded 2025 edition has four clubs. The older 2023 cup was added after the rating run.
import { after, before, test } from "node:test";
import assert from "node:assert/strict";
import pg from "pg";
import { context, get, skip } from "./context.mjs";

let db;
before(async () => {
  if (skip) return;
  db = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await db.connect();
});
after(() => db?.end());

test("canceled fixtures cannot establish or reverse relegation or a European place", { skip }, async () => {
  await db.query(`
    INSERT INTO agg.league_levels(competition_id,entry_level,level,teams,links,linked,run_id,tier)
      SELECT 1,1500,1500,4,0,true,max(run_id),1 FROM agg.team_elo ON CONFLICT (competition_id) DO UPDATE SET tier=1;
    INSERT INTO core.seasons(id,label) VALUES (2026,'2026/2027') ON CONFLICT DO NOTHING;
    INSERT INTO core.competitions(id,name,kind) VALUES (94402,'Champions League','cup');
    INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label)
      VALUES (94401,1,2026,'2026/2027'), (94402,94402,2026,'2026/2027');
    INSERT INTO core.rounds(id,competition_season_id,name,stage)
      VALUES (94401,94402,'CL qualifiers','qualifying'), (94402,94402,'CL groups','group');
    INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,round_id)
      VALUES (94401,94401,2026,'pitchapi','canceled',1,2,NULL), (94402,94401,2026,'pitchapi','canceled',3,2,NULL),
             (94403,94402,2026,'pitchapi','canceled',2,1,94402);`);
  const fates = async () => (await get("/api/rankings/fates?competition=l_3FJFUl&season=2025/2026")).body.teams;
  assert.deepEqual(await fates(), {});
  // A canceled appearance this season cannot inflate the denominator either.
  await db.query(`
    INSERT INTO core.teams(id,name) VALUES (94405,'Reserve team');
    INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id)
      VALUES (94406,1,2025,'pitchapi','canceled',1,94405)`);
  // Three clubs scheduled out of four are enough to infer the fourth has left.
  await db.query("UPDATE core.matches SET status='not_started' WHERE id IN (94401,94402)");
  assert.deepEqual(await fates(), { t_aaaaa4: "relegation" });
  await db.query(`
    INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,round_id)
      VALUES (94404,94401,2026,'pitchapi','canceled',1,4,NULL), (94405,94402,2026,'pitchapi','not_started',1,2,94401)`);
  assert.deepEqual(await fates(), { t_aaaaa1: "cl-q", t_aaaaa2: "cl-q", t_aaaaa4: "relegation" });
  await db.query("UPDATE core.matches SET status='not_started' WHERE id IN (94403,94404)");
  assert.deepEqual(await fates(), { t_aaaaa1: "cl", t_aaaaa2: "cl" });
});

test("a later rating cannot change a historical kickoff in either live read", { skip }, async () => {
  const starts = async () => {
    const single = (await get("/api/forecasts/live?match=m_xtime1")).body;
    const { matches } = (await get("/api/forecasts/live?matches=m_xtime1,m_aaaaa6")).body;
    assert.deepEqual(single.points[0], matches.m_xtime1.points[0]);
    return [single.points[0], matches.m_aaaaa6.points[0]];
  };
  const initial = await starts();
  const result = await db.query("UPDATE agg.team_elo SET elo_after=elo_after+30 WHERE team_id=1 AND season_id=2025");
  assert.ok(result.rowCount > 0);
  assert.deepEqual(await starts(), initial);
  // A rating at the same instant is also ineligible. A date alone excludes that whole UTC day.
  await db.query(`
    INSERT INTO agg.team_elo(match_id,team_id,season_id,kickoff_at,elo_before,elo_after,expected,result,run_id)
      SELECT 94412,team_id,2023,'2023-07-20T19:00Z',1500,1810,0.5,1,run_id FROM agg.team_elo WHERE match_id=1;
    UPDATE core.matches SET kickoff_at=NULL WHERE id=api.internal_id('match','m_xtime2');`);
  const strengths = (id) => context.reader.read("SELECT home_elo,away_elo FROM api.match_strengths WHERE match_key=api.internal_id('match',$1)", [id]);
  for (const id of ["m_xtime1", "m_xtime2"])
    assert.deepEqual(await strengths(id), [{ home_elo: 1552, away_elo: 1478 }]);
  await db.query(`UPDATE agg.team_elo SET kickoff_at='2023-07-20T10:00Z' WHERE match_id=94412`);
  assert.deepEqual(await strengths("m_xtime1"), [{ home_elo: 1810, away_elo: 1810 }]);
  assert.deepEqual(await strengths("m_xtime2"), [{ home_elo: 1552, away_elo: 1478 }]);
});

test("without an eligible Elo, keep a published forecast and withhold an unsupported one", { skip }, async () => {
  const original = (await get("/api/forecasts/live?match=m_aaaaa6")).body.rates;
  await db.query(`
    DELETE FROM agg.team_elo WHERE team_id=3;
    UPDATE core.matches SET kickoff_at='2023-07-01T10:00Z', match_date='2023-07-01' WHERE id=api.internal_id('match','m_xtime3');`);
  assert.equal((await get("/api/forecasts/live?match=m_xtime3")).response.status, 404);
  const { matches } = (await get("/api/forecasts/live?matches=m_xtime3,m_aaaaa6")).body;
  assert.equal(matches.m_xtime3, null);
  assert.deepEqual(matches.m_aaaaa6.rates, original);
});
