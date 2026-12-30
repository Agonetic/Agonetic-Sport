// The minute of a goal, a card, a change or a shot is the one being played, as the press writes it, whichever source gave the
// match (docs/audits/2026-12-30/FAILURE_MODES_GOAL_MINUTES.md, migration 305).
//   GA1  the same match from the two sources is told at the same minutes by every answer that carries one, and by the
//        curve; the kicks after extra time keep theirs;
//   GA2  an answer kept with its tag is renewed when the match's clock arrives, though neither its revision nor its version
//        moved; the match of the other source keeps its tag;
//   GA3  until then each answer is what it was.
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import pg from "pg";
import { counting, skip } from "./context.mjs";

// [kind, half, the minute gone by in an Opta file with seconds, PitchAPI's minute and added time, side, player]
const PLAYED = [
  ["goal", "first_half", 16, 17, 0, 1, 101],
  ["yellow_card", "first_half", 45, 45, 1, 2, 103],
  ["substitution", "second_half", 45, 46, 0, 1, 102],
  ["goal", "second_half", 80, 81, 0, 1, 101],
  ["red_card", "second_half", 85, 86, 0, 2, 103],
  ["goal", "second_half", 92, 90, 3, 2, 104],
];
const made = {};
let owner;
const clock = (on) => owner.query(on
  ? "INSERT INTO ops.elapsed_minutes(match_id, family) SELECT m, f::ops.fetch_family FROM unnest($1::int[]) m, unnest(ARRAY['events','shots']) f"
  : "DELETE FROM ops.elapsed_minutes WHERE match_id = ANY($1::int[])", [Object.values(made)]);

before(async () => {
  if (skip) return;
  owner = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await owner.connect();
  const x = (sql, values = []) => owner.query(sql, values);
  const { rows: [{ id: edition }] } = await x("SELECT id FROM core.competition_seasons WHERE cup_key='openligadb:extra-time-test:2023/2024'");
  for (const key of ["m_opta01", "m_pitch1"]) {
    const opta = key === "m_opta01";
    const { rows: [{ id }] } = await x(
      `INSERT INTO core.matches(competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date,kickoff_at)
       VALUES ($1,2023,'pitchapi','finished',1,2,2,1,'2023-07-22','2023-07-22T19:00:00Z') RETURNING id`, [edition]);
    made[key] = id;
    await x("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES ('match','pitchapi',$1,$2)", [key, id]);
    await x("INSERT INTO core.match_coverage(season_id,match_id,events,shots) VALUES (2023,$1,'ok','ok') ON CONFLICT (season_id,match_id) DO UPDATE SET events='ok',shots='ok'", [id]);
    const rows = [...PLAYED, ["goal", "penalties", 120, 120, 0, 1, 102]];
    for (const [i, [kind, half, gone, minute, added, team, player]] of rows.entries()) {
      const at = opta ? [gone, null] : [minute, added];
      await x("INSERT INTO core.match_events(season_id,match_id,team_id,seq,event_type,minute,minute_added,period,player_id) VALUES (2023,$1,$2,$3,$4,$5,$6,$7,$8)",
        [id, team, i + 1, kind, ...at, half, player]);
      // PitchAPI names its shots, and gives an added time only where there is one: its row alone does not say it is PitchAPI's.
      if (kind === "goal")
        await x("INSERT INTO core.shots(season_id,match_id,team_id,shot_no,provider_shot_key,period,minute,minute_added,player_id,xg,outcome) VALUES (2023,$1,$2,$3,$4,$5,$6,$7,$8,0.3,'goal')",
          [id, team, i + 1, opta ? String(2700000000 + i) : `s_abcde${i}`, half, at[0], opta ? null : added || null, player]);
    }
  }
});
after(() => owner?.end());

// A minute as the site writes it: 45+1 whether it came as 46 in the first half or as 45 and 1.
const END = { FirstHalf: 45, first_half: 45, SecondHalf: 90, second_half: 90 };
const written = ({ minute, minute_added: added }, period) => {
  const end = END[period];
  const extra = added || (end && minute > end ? minute - end : 0);
  return extra ? `${added ? minute : end}+${extra}` : String(minute);
};
const ANSWERS = {
  "/api/matches/ID/events": (body) => body.data.events.map((e) => [e.event_type, written(e, e.period)]),
  "/api/matches/ID/shots": (body) => body.data.periods.flatMap((p) => p.shots.map((s) => ["shot", written(s, p.period)])),
  "/api/forecasts/live?match=ID": (body) => body.events.map((e) => [e.kind, written({ minute: e.minute, minute_added: e.added })]),
};
const TOLD = {
  "/api/matches/ID/events": [["goal", "17"], ["yellowcard", "45+1"], ["substitution", "46"], ["goal", "81"], ["redcard", "86"], ["goal", "90+3"], ["goal", "120"]],
  "/api/matches/ID/shots": [["shot", "17"], ["shot", "81"], ["shot", "90+3"], ["shot", "120"]],
  "/api/forecasts/live?match=ID": [["goal", "17"], ["goal", "81"], ["red", "86"], ["goal", "90+3"]],
};

test("GA1, GA3: every answer gives the minute being played, whichever source gave the match", { skip }, async () => {
  const ask = counting();
  const read = async (route, key) => {
    const { status, body } = await ask(route.replace("ID", key));
    assert.equal(status, 200, `${route} ${key}`);
    return body;
  };
  for (const route of Object.keys(ANSWERS)) {
    const [opta, pitch] = [await read(route, "m_opta01"), await read(route, "m_pitch1")];
    assert.notDeepEqual(ANSWERS[route](opta), TOLD[route], `${route}: the minutes of the file, as before the first import`);
    assert.deepEqual(ANSWERS[route](pitch), TOLD[route], route);
  }
  await clock(true);
  try {
    for (const route of Object.keys(ANSWERS))
      for (const key of ["m_opta01", "m_pitch1"]) assert.deepEqual(ANSWERS[route](await read(route, key)), TOLD[route], `${route} ${key}`);
    // The curve turns at the minute the page writes, for the two alike.
    const [opta, pitch] = [await read("/api/forecasts/live?match=ID", "m_opta01"), await read("/api/forecasts/live?match=ID", "m_pitch1")];
    assert.deepEqual(opta.points.map((p) => p.score), pitch.points.map((p) => p.score));
    assert.deepEqual([16, 17].map((minute) => opta.points[minute].score), [[0, 0], [1, 0]]);
  } finally {
    await clock(false);
  }
});

test("GA2: an answer kept with its tag is renewed when the match's clock arrives", { skip }, async () => {
  const ask = counting();
  const routes = Object.keys(ANSWERS);
  const tags = {};
  for (const key of Object.keys(made))
    for (const route of routes) {
      const path = route.replace("ID", key);
      tags[path] = (await ask(path)).etag;
      assert.equal((await ask(path, { "if-none-match": tags[path] })).status, 304, path);
    }
  await clock(true);
  try {
    for (const route of routes) {
      const path = route.replace("ID", "m_opta01");
      const again = await ask(path, { "if-none-match": tags[path] });
      assert.equal(again.status, 200, path);
      assert.notEqual(again.etag, tags[path], path);
      assert.deepEqual(ANSWERS[route](again.body), TOLD[route], path);
      assert.equal((await ask(path, { "if-none-match": again.etag }, "HEAD")).status, 304, path);
    }
    const other = "/api/matches/m_pitch1/events";
    assert.equal((await ask(other, { "if-none-match": tags[other] })).status, 304, "a match whose minutes did not move is not sent again");
  } finally {
    await clock(false);
  }
});
