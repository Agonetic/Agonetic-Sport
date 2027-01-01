import assert from "node:assert/strict";
import { before, test } from "node:test";
import pg from "pg";
import { get, skip } from "./context.mjs";
import { matchPhases } from "../../../dashboard/frontend/src/services/match-phases.js";

before(async () => {
  if (skip) return;
  const db = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await db.connect();
  try {
    // In match 3 team 1 conceded the only goal, to team 3. Team 1 visits team 4 in match 5.
    await db.query(`INSERT INTO core.match_actions
      (season_id,match_id,ordinal,team_id,event_id,period_code,minute,second,x,y,type_code,outcome_code,qualifiers)
      VALUES (2025,1,1,1,11,1,11,0,85,40,16,1,'{"128":null,"20":"28"}'),
             (2025,3,1,1,31,1,13,0,6,46,16,1,'{"28":null}'),
             (2025,4,1,4,41,1,20,0,87,47,15,1,'{"82":"blocked"}'),
             (2025,4,2,4,42,1,22,0,8,50,16,1,'20:1; 28:; 128:3'),
             (2025,4,3,4,43,1,23,0,7,44,16,1,'{"28":false}'),
             (2025,5,1,4,51,1,22,0,91,45,13,0,NULL)`);
  } finally { await db.end(); }
});

test("the own goal leaves the prior game in the average with no attempts", { skip }, async () => {
  const { body: { data } } = await get("/api/matches/m_aaaaa5/advanced/actions");
  assert.deepEqual(data.prior.home, [[[87, 47, false, false]]]);
  assert.equal(data.prior.away.length, 2);
  assert.deepEqual(data.prior.away.flat(), [[85, 40, true, true]]);
});

test("an own goal stays on the scoring timeline without earning a shot on target or finishing value", { skip }, async () => {
  const { body: { data: current } } = await get("/api/matches/m_aaaaa3/advanced/actions");
  const phases = matchPhases(current, [{ id: "31", side: "home", goal: true, ownGoal: true, score: [0, 1] }]);
  assert.equal(phases.finishes.length, 1);
  const { end } = phases.finishes[0];
  assert.equal(end.onTarget, false);
  assert.equal(end.localValue, undefined);
  assert.doesNotMatch(JSON.stringify(current), /qualifiers|flags|"28"/);
  const { body: { data: normal } } = await get("/api/matches/m_aaaaa1/advanced/actions");
  assert.equal(normal.actions[0].onTarget, true);
  assert.equal(normal.actions[0].localValue, 1);
  const { body: { data: mixed } } = await get("/api/matches/m_aaaaa4/advanced/actions");
  assert.deepEqual(mixed.actions.filter(a => a.goal).map(a => a.onTarget), [false, false]);
});
