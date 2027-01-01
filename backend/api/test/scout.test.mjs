// GET /api/read/players/scout: a search by age, position, level and several statistics at once, written before the
// route (backend/api/src/routes/scout.mjs).
import { before, test } from "node:test";
import assert from "node:assert/strict";
import pg from "pg";
import { get, skip } from "./context.mjs";

const LEAGUE = "l_v0009501";
const key = (n) => `p_v${String(n).padStart(7, "0")}`;
const team = (n) => `t_v${String(n).padStart(7, "0")}`;
// Ten centre forwards at 900 minutes: the n-th scores n goals, and shoots the other way round. The oldest are the best.
const FORWARDS = Array.from({ length: 10 }, (_, i) => ({ id: 9501 + i, goals: i + 1, shots: 40 - 2 * i, age: 18 + i, score: 45 + i }));
const PLAYERS = [
  ...FORWARDS.map((p) => ({ ...p, role: "centre_forward", minutes: 900, team: 9500 + (p.id % 2) })),
  { id: 9521, goals: 9, shots: 30, age: 20, score: 60, role: "winger", minutes: 900, team: 9500 },
  { id: 9522, goals: 30, shots: 90, age: 20, score: 80, role: "centre_forward", minutes: 900, team: 9500, women: true },
  { id: 9523, goals: 30, shots: 90, age: 20, score: 80, role: "centre_forward", minutes: 300, team: 9500 },
  // Shots known on one match alone, and nobody knows his age.
  { id: 9524, goals: 20, shots: 9, shotMinutes: 90, age: null, score: 58, role: "centre_forward", minutes: 900, team: 9501 },
];

before(async () => {
  if (skip) return;
  const db = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await db.connect();
  const { rows } = await db.query("SELECT column_name AS name FROM information_schema.columns WHERE table_schema='agg' AND table_name='player_list_editions' AND is_nullable='NO'");
  const counts = Object.fromEntries(rows.filter(({ name }) => name.endsWith("_count")).map(({ name }) => [name, 0]));
  const vector = Object.fromEntries(Array.from({ length: 10 }, (_, i) => [`e${i + 1}`, 0]));
  const insert = (table, row) =>
    db.query(
      `INSERT INTO ${table}(${Object.keys(row).join(",")}) VALUES (${Object.keys(row).map((_, i) => `$${i + 1}`).join(",")}) ON CONFLICT DO NOTHING`,
      Object.values(row),
    );
  try {
    await db.query("BEGIN");
    await insert("core.competitions", { id: 9501, name: "Essai League", kind: "league" });
    await insert("core.competition_seasons", { id: 9501, competition_id: 9501, season_id: 2025, native_label: "2025/2026", is_current: true });
    for (const id of [9500, 9501]) await insert("core.teams", { id, name: `Essai ${id}` });
    const run = (await db.query("SELECT id FROM agg.level_runs WHERE season_id=2025 AND status='published' LIMIT 1")).rows[0].id;
    for (const p of PLAYERS) {
      await insert("core.players", { id: p.id, name: `Essai ${p.id}`, birth_date: p.age && `${2026 - p.age}-01-01` });
      await insert("agg.player_embeddings", { season_id: 2025, player_id: p.id, minutes: Math.max(450, p.minutes), women: Boolean(p.women), ...vector });
      await insert("agg.player_level", {
        season_id: 2025, player_id: p.id, position: p.role, team_id: p.team, universe: p.women ? "women" : "men", eligible: true, linked: true, minutes: p.minutes,
        level: 0, own: 0, blocks: 0, starts: 0, club: 0, start_share: 1, club_level: 0, score: p.score, rank: 1, position_rank: 1, run_id: run,
      });
      await insert("agg.player_list_teams", { season_id: 2025, competition_season_id: 9501, player_id: p.id, team_id: p.team, first_order: 1 });
      await insert("agg.player_list_editions", {
        ...counts, competition_season_id: 9501, player_id: p.id, season_id: 2025, matches: Math.round(p.minutes / 90), total_minutes: p.minutes, unknown_matches: 0,
        starts: 10, known_starts: 10, identity_match_id: 1,
        goals_sum: p.goals, goals_count: 10, goals_minutes: p.minutes, shots_sum: p.shots, shots_count: 10, shots_minutes: p.shotMinutes ?? p.minutes,
      });
    }
    await db.query("COMMIT");
  } catch (error) {
    await db.query("ROLLBACK");
    throw error;
  } finally {
    await db.end();
  }
});

const ask = (query) => get(`/api/read/players/scout?depth=full&season=2025/2026&leagues=${LEAGUE}&${query}`);
const scout = async (query) => {
  const { response, body } = await ask(query);
  assert.equal(response.status, 200, JSON.stringify(body?.error));
  return body.data;
};
const ids = (data) => data.players.map((p) => p.id);

test("SC-1: each statistic by 90 minutes and by its place at the player's own position, the best first", { skip }, async () => {
  const data = await scout("metrics=goals&limit=3");
  assert.deepEqual([data.season, data.minutes, data.metrics, data.total], ["2025/2026", 450, ["goals"], 12]);
  assert.deepEqual(ids(data), [key(9524), key(9510), key(9509)]);
  assert.deepEqual(data.players[1], {
    id: key(9510), name: "Essai 9510", age: 27, role: "centre_forward", position: "Avant-centre", team: { id: team(9500), name: "Essai 9500" }, score: 54,
    matches: 10, minutes: 900, peers: 11, values: { goals: 1 }, ranks: { goals: 86 }, mean: 86,
  });
  const [winger] = (await scout("metrics=goals&positions=winger")).players;
  assert.deepEqual([winger.id, winger.peers, winger.ranks.goals], [key(9521), 1, 50], "alone at his position: half of the ties, himself");
});

test("SC-2: two statistics that pull apart: the mean of the two places decides, and who is not measured is counted", { skip }, async () => {
  const data = await scout("metrics=goals,shots&positions=centre_forward&limit=50");
  assert.equal(data.total, 10, "9524's shots are known on 90 minutes: he is left out");
  assert.equal(data.unmeasured, 1);
  const first = data.players.find((p) => p.id === key(9501));
  assert.deepEqual([first.ranks, first.values], [{ goals: 5, shots: 95 }, { goals: 0.1, shots: 4 }]);
  assert.ok(data.players.every((p, i) => !i || data.players[i - 1].mean >= p.mean));
});

test("SC-3: an age, a level and a club to leave out narrow the answer, never the group each is measured against", { skip }, async () => {
  const young = await scout("metrics=goals&positions=centre_forward&maxAge=20");
  assert.deepEqual(ids(young), [key(9503), key(9502), key(9501)], "an unknown age is not said to be under the limit");
  assert.deepEqual([young.players[0].ranks.goals, young.players[0].peers, young.unknownAges], [23, 11, 1]);
  assert.deepEqual(ids(await scout("metrics=goals&positions=centre_forward&minAge=26")), [key(9510), key(9509)]);
  assert.deepEqual(ids(await scout("metrics=goals&positions=centre_forward&maxAge=20&minScore=46.5")), [key(9503)]);
  assert.deepEqual(ids(await scout(`metrics=goals&positions=centre_forward&maxAge=20&without=${team(9501)}`)), [key(9502)]);
});

test("SC-4: named players are measured as they are, in the order asked, whatever they lack", { skip }, async () => {
  const data = await scout(`metrics=goals,shots&among=${key(9524)},${key(9501)},${key(9521)}`);
  assert.deepEqual(ids(data), [key(9524), key(9501), key(9521)]);
  assert.deepEqual([data.players[0].values, data.players[0].mean, data.players[0].age], [{ goals: 2, shots: null }, null, undefined]);
  assert.deepEqual(ids(await scout(`metrics=goals&among=${key(9523)}`)), [], "under the minutes, no measure");
});

test("SC-5: men and women are two groups", { skip }, async () => {
  const data = await scout("metrics=goals&universe=women");
  assert.deepEqual([ids(data), data.players[0].peers], [[key(9522)], 1]);
});

test("SC-6: what is not known is refused, and so is the read without its depth", { skip }, async () => {
  for (const bad of [
    "", "metrics=", "metrics=rating", "metrics=goals,goals", "metrics=goals&positions=striker", "metrics=goals&maxAge=12", "metrics=goals&maxAge=20&minAge=30",
    "metrics=goals&minutes=10", "metrics=goals&limit=51", "metrics=goals&among=x", "metrics=goals&universe=all", "metrics=goals&without=9", "metrics=goals&minScore=101",
    "metrics=goals&page=2", "metrics=goals,assists,xg,npxg,xa,shots,dribbles,tackles,saves",
  ])
    assert.equal((await ask(bad)).response.status, 400, bad);
  assert.equal((await get(`/api/read/players/scout?season=2025/2026&leagues=${LEAGUE}&metrics=goals`)).response.status, 400);
});

test("SC-7: every statistic it names can be asked, and a season nobody knows is an empty answer", { skip }, async () => {
  const { SCOUT_KEYS } = await import("../src/routes/scout.mjs");
  for (let i = 0; i < SCOUT_KEYS.length; i += 8) await scout(`metrics=${SCOUT_KEYS.slice(i, i + 8).join(",")}`);
  const none = await get("/api/read/players/scout?depth=full&season=2030/2031&leagues=all&metrics=goals");
  assert.deepEqual([none.response.status, none.body.data.players], [200, []]);
});
