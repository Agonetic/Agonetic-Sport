// « S'il signe là » (src/routes/signing.mjs, src/signing.mjs; docs/FAILURE_MODES_SIGNING.md). The pairs of
// backend/tests/fixtures/signing_pairs.json are those backend/tests/test_signing.py checks on the worker's formulas; its players, clubs
// and coefficients are invented, and the route is asked on them here.
import { before, test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import pg from "pg";
import { isWinter, logit, percent, price, translate, vector } from "../src/signing.mjs";
import { createSigningRoute } from "../src/routes/signing.mjs";
import { counting, get, skip } from "./context.mjs";

const { model, players, clubs, pairs } = JSON.parse(readFileSync(new URL("../../tests/fixtures/signing_pairs.json", import.meta.url), "utf8"));
const near = (actual, expected, what) => assert.ok(Math.abs(actual - expected) < 1e-9, `${what}: ${actual} against ${expected}`);
const STATS = ["goals", "shots", "box_touches", "key_passes", "assists", "dribbles", "passes", "final_third_passes", "tackles", "interceptions"];

test("the same calculation as the worker's", () => {
  for (const pair of pairs) {
    const player = players[pair.player], club = clubs[pair.club], what = `${pair.player}, ${pair.club}, ${pair.winter}`;
    const row = vector(player, club, pair.winter);
    assert.equal(row.length, model.features.length);
    row.forEach((v, i) => near(v, pair.vector[i], `${what}, ${model.features[i]}`));
    for (const [fee, chance] of Object.entries(pair.chances))
      near(1 / (1 + Math.exp(-(logit(model, player, club, pair.winter) + price(model.fee, Number(fee))))), chance, `${what}, ${fee} M€`);
    pair.stats.forEach((expected, stat) => {
      const got = translate(model, player, club, stat, pair.winter);
      assert.equal(got === null, expected === null, `${what}, ${STATS[stat]}`);
      expected?.forEach((v, i) => near(got[i], v, `${what}, ${STATS[stat]}`));
    });
  }
});

test("a chance stays between 3 and 92, and the window follows the month", () => {
  assert.deepEqual([-9, 0, 9].map(percent), [3, 50, 92]);
  assert.deepEqual(["2026-01-31", "2026-02-01", "2026-08-31", "2026-09-01"].map(isWinter), [true, false, false, true]);
});

// Ligue 1 is of the five: clubs 1 and 2. Clubs 3 and 4 play elsewhere, player 103 (the dearest) at club 3 and player 102 at
// club 4; player 104 plays at club 1. 102's league does not publish the touches in the box.
const ABROAD = 9301, MODEL_ID = 41;
const FORWARD = { ...players.forward, club: 3, league: ABROAD }, MIDFIELDER = { ...players.midfielder, club: 4, league: ABROAD };
const DEFENDER = { ...players.defender, club: 1, league: 1 };
const THERE = { 1: { ...clubs.strong, league: 1 }, 2: { ...clubs.weak, league: 1 } };

for (const [label, intercept, fee, low, high] of [
  ["the peak at fifteen million", -0.575, [0, 0, 0.24, -0.6], 36, 52],
  ["the rounded inputs on the page", 0.0204, [0.00004, 0, 0, 0], 50, 50],
]) test(`one transfer includes every chance the slider can show, including ${label}`, async () => {
  const payload = { ...model, coef: model.coef.map(() => 0), intercept, fee };
  let neighbour;
  const read = async (sql, args) => {
    if (sql.includes("api.signing_models")) return [{ id: MODEL_ID, as_of: "2025-09-01", payload }];
    if (sql.includes("api.signing_players")) return [{ player_key: 103, team_key: 3, data: FORWARD }];
    if (sql.includes("api.signing_arrivals")) {
      neighbour = args[2];
      return [];
    }
    if (sql.includes("api.signing_clubs")) return [{ team_key: 1, data: THERE[1] }];
    assert.fail(sql);
  };
  const route = createSigningRoute(read, { versioned: (_req, _params, _spec, answer) => answer(read) });
  const { dots } = await route({}, "/api/forecasts/signing", new URLSearchParams("player=p_aaaab3&club=t_aaaaa1"));
  near(neighbour, intercept + price(fee, 15), "nearest past transfers use the full fit");
  assert.deepEqual(Object.keys(dots).map(Number), Array.from({ length: high - low + 1 }, (_, i) => low + i));
  for (const shares of Object.values(dots)) assert.equal(shares.length, 100);
});

before(async () => {
  if (skip) return;
  const db = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await db.connect();
  const x = (sql, values) => db.query(sql, values);
  try {
    await x("INSERT INTO core.competitions(id,name,country_code,kind) VALUES ($1,'Ligue Ailleurs','FRA','league')", [ABROAD]);
    await x("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES ('competition','pitchapi','l_9ailleu',$1)", [ABROAD]);
    await x("INSERT INTO agg.signing_models(id,version,as_of,arrivals,priced,payload) VALUES ($1,'signing-v1','2025-09-01',900,700,$2)", [MODEL_ID, model]);
    await x("INSERT INTO agg.signing_runs(as_of,players,clubs) VALUES ('2025-09-06',3,2)");
    for (const [id, data] of [[103, FORWARD], [102, MIDFIELDER], [104, DEFENDER]]) await x("INSERT INTO agg.signing_players(player_id,data) VALUES ($1,$2)", [id, data]);
    for (const [id, data] of Object.entries(THERE)) await x("INSERT INTO agg.signing_clubs(team_id,data) VALUES ($1,$2)", [id, data]);
    await x("DELETE FROM core.player_market_values WHERE player_id IN (102,103,104)");
    await x(`INSERT INTO core.player_market_values(player_id,valued_at,value_eur,source,as_of) VALUES
      (103,'2025-08-01',21400000,'transfermarkt','2025-08-02'), (102,'2025-08-01',9000000,'transfermarkt','2025-08-02')`);
    // Ten past arrivals of new players, two of them the same man; 103's own is never his neighbour.
    for (let n = 0; n < 10; n++) await x("INSERT INTO core.players(id,name) VALUES ($1,$2)", [9310 + n, `Recrue ${n}`]);
    const arrival = (player, to, opened, line, share, said, fee) =>
      x(`INSERT INTO agg.signing_arrivals(model_id,player_id,from_team_id,team_id,opened_on,line,logit,before_share,age,gap,fee,loan,share,said)
         VALUES ($1,$2,3,$3,$4,$5,0.1,0.8,25,1,$6,false,$7,$8)`, [MODEL_ID, player, to, opened, line, fee, share, said]);
    await arrival(103, 1, "2024-07-01", "A", 0.5, 0.4, 3);
    for (let n = 0; n < 10; n++) await arrival(9310 + n, 1 + (n % 2), n < 5 ? "2025-01-01" : "2024-07-01", n === 9 ? "D" : "A", (10 - n) / 10.5, n === 1 ? null : 0.25, n * 4);
    await arrival(9310, 2, "2023-07-01", "A", 0.05, 0.3, 90);
  } finally { await db.end(); }
});

const PLAYER = "/api/forecasts/signing?player=", EXAMPLE = "/api/forecasts/signing-example";

function checkProjections(body, player) {
  assert.deepEqual(body.clubs.map((c) => c.id).sort(), ["t_aaaaa1", "t_aaaaa2"]);
  for (const club of body.clubs) {
    const data = THERE[club.id.at(-1)];
    assert.equal(club.league, "l_3FJFUl");
    assert.ok(Math.abs(club.z - logit(model, player, data, true)) < 1e-3);
    const expected = body.stats.map((stat) =>
      translate(model, player, data, STATS.indexOf(stat), true).map((value) => Math.round(value * 1000) / 1000));
    assert.deepEqual(club.to, expected, `${body.player.id} at ${club.id}`);
  }
}

test("the example is the dearest player outside the five leagues, at every club, at his value", { skip }, async () => {
  const { response, body } = await get(EXAMPLE);
  assert.equal(response.status, 200);
  assert.deepEqual([body.asOf, body.winter, body.player.id, body.player.name, body.player.team.id], ["2025-09-06", true, "p_aaaab3", "Hugo Sud", "t_aaaaa3"]);
  assert.equal(body.player.price, 20); // 21.4 M€, by steps of five
  assert.deepEqual(body.stats, ["goals", "shots", "box_touches", "key_passes", "dribbles", "passes", "tackles"]);
  checkProjections(body, FORWARD);
  assert.deepEqual(body.leagues, [{ id: "l_3FJFUl", name: "Ligue 1" }]);
  // The club it opens on: the strongest where he would start, else the one with his best chance.
  const chance = (c) => percent(c.z + price(model.fee, 20));
  const starts = body.clubs.filter((c) => chance(c) >= 50);
  const strength = (c) => THERE[c.id.at(-1)].elo;
  const best = starts.length ? starts.sort((a, b) => strength(b) - strength(a))[0] : body.clubs.sort((a, b) => chance(b) - chance(a))[0];
  assert.equal(body.best, best.id);
  assert.deepEqual(body.fee, [model.fee[0], model.fee[2], model.fee[3]]);
  assert.deepEqual(body.record, { arrivals: model.judged, since: model.since, bars: model.bars });
  // The largest fee of each club in the last two windows forecast, with what was said before: 25 for a quarter.
  assert.deepEqual(body.past.map((p) => [p.to.id, p.fee, p.said]), [["t_aaaaa1", 32, 25], ["t_aaaaa2", 36, 25]].sort((a, b) => b[1] - a[1]));
  // Whom to look at next: another club's player, never the one shown.
  assert.deepEqual(body.ideas.map((p) => [p.id, p.team]), [["p_aaaab2", "Union Sud"]]);
});

test("a player asked for: his own club is not a destination, a stat his league does not publish is not shown", { skip }, async () => {
  const defender = (await get(`${PLAYER}p_aaaab4`)).body;
  assert.deepEqual([defender.player.id, defender.clubs.map((c) => c.id)], ["p_aaaab4", ["t_aaaaa2"]]);
  assert.equal(defender.player.price, 15); // no value: a usual price
  // The model holds nothing for the defenders' stats here: the chance stands alone.
  assert.deepEqual([defender.stats, defender.now, defender.clubs[0].to], [[], [], []]);
  const midfielder = (await get(`${PLAYER}p_aaaab2`)).body;
  assert.deepEqual(midfielder.stats, ["key_passes", "goals", "shots", "passes", "tackles", "interceptions"]); // assists: not fitted
  checkProjections(midfielder, MIDFIELDER);
  assert.deepEqual(midfielder.ideas.map((p) => p.id), ["p_aaaab3"]);
});

test("one transfer: the nearest past ones, one per player, never his own, and a hundred seasons per chance", { skip }, async () => {
  const { body } = await get(`${PLAYER}p_aaaab3&club=t_aaaaa1`);
  const ids = body.near.map((p) => p.player.name);
  assert.equal(body.near.length, 7);
  assert.equal(new Set(ids).size, 7);
  assert.ok(!ids.includes("Hugo Sud") && !ids.includes("Recrue 9"), "himself, or a defender");
  assert.deepEqual(body.near.map((p) => p.share), body.near.map((p) => p.share).sort((a, b) => a - b));
  const z = logit(model, FORWARD, THERE[1], true);
  const reach = [0, 80].map((fee) => percent(z + price(model.fee, fee))).sort((a, b) => a - b);
  assert.deepEqual(Object.keys(body.dots).map(Number), Array.from({ length: reach[1] - reach[0] + 1 }, (_, i) => reach[0] + i));
  for (const [chance, shares] of Object.entries(body.dots)) {
    assert.equal(shares.length, 100);
    assert.equal(shares.filter((v) => v > 50).length, Number(chance));
  }
  assert.deepEqual((await get(`${EXAMPLE}?club=t_aaaaa1`)).body, body);
});

test("retired club ids keep their rankings and both signing destinations, including the own-club exclusion", { skip }, async (t) => {
  const db = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await db.connect();
  try {
    await db.query(`INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
      VALUES ('team','pitchapi','t_old52a',1,false)`);
    for (const path of ["/api/rankings/club?club=", PLAYER + "p_aaaab3&club=", EXAMPLE + "?club="]) await t.test(path, async () => {
      const current = await get(path + "t_aaaaa1");
      const old = await get(path + "t_old52a");
      assert.equal(current.response.status, 200);
      assert.equal(old.response.status, 200);
      assert.deepEqual(old.body, current.body);
    });
    assert.equal((await get(PLAYER + "p_aaaab4&club=t_old52a")).response.status, 404);
  } finally { await db.end(); }
});

test("what cannot be answered", { skip }, async () => {
  for (const [path, status] of [
    ["/api/forecasts/signing", 400], [`${PLAYER}bad`, 400], [`${PLAYER}p_aaaab3&club=bad`, 400], [`${PLAYER}p_aaaab3&fee=3`, 400],
    // The open address takes no player: his figures are the plan's.
    [`${EXAMPLE}?player=p_aaaab2`, 400],
    [`${PLAYER}p_aaaab3&club=t_zzzzzz`, 404], [`${PLAYER}p_aaaab3&club=t_aaaaa4`, 404], [`${PLAYER}p_aaaab4&club=t_aaaaa1`, 404], [`${PLAYER}p_aaaab1&club=t_aaaaa1`, 404],
  ]) assert.equal((await get(path)).response.status, status, path);
  // A player with too few minutes, or a keeper, or unknown: a plain answer, and whom to look at instead.
  const { response, body } = await get(`${PLAYER}p_aaaab1`);
  assert.deepEqual([response.status, body.player, body.clubs, body.ideas.map((p) => p.id)], [200, null, undefined, ["p_aaaab3", "p_aaaab2"]]);
});

test("the players kept the evening before give the answer all of them give, and the whole is read when they cannot", { skip }, async () => {
  const db = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await db.connect();
  const x = (sql, values) => db.query(sql, values);
  const day = (await x("SELECT as_of FROM api.signing_runs")).rows[0].as_of;
  // Emulate publication by the calculator, including the marks it observed.
  const ideas = (players, asOf = day) => x(`WITH observed AS (DELETE FROM ops.signing_idea_changes)
    UPDATE agg.signing_models SET payload = jsonb_set(payload, '{ideas}', $1)`, [JSON.stringify({ asOf, players })]);
  const ask = counting(), all = (statement) => /DISTINCT ON \(p\.team_key\)/.test(statement) && !/'ideas'/.test(statement);
  const added = [];
  try {
    // Twelve more clubs elsewhere, two players each: the second worth as much as the first, or more than the first of the next club.
    for (let n = 0; n < 12; n++) {
      await x("INSERT INTO core.teams(id,name) VALUES ($1,$2)", [9330 + n, `Club ${n}`]);
      for (const [id, value] of [[9340 + n, 30e6 - 2e6 * n], [9360 + n, 30e6 - 2e6 * (n + (n % 2 ? 0 : 3))]]) {
        added.push(id);
        await x("INSERT INTO core.players(id,name) VALUES ($1,$2)", [id, `Joueur ${id}`]);
        await x("INSERT INTO agg.signing_players(player_id,data) VALUES ($1,$2)", [id, { ...FORWARD, club: 9330 + n }]);
        await x("INSERT INTO core.player_market_values(player_id,valued_at,value_eur,source,as_of) VALUES ($1,'2025-08-01',$2,'transfermarkt','2025-08-02')", [id, value]);
      }
    }
    const whole = await ask(EXAMPLE), midfielder = await ask(`${PLAYER}p_aaaab2`);
    assert.equal(whole.statements.filter(all).length, 1);
    assert.equal(whole.body.ideas.length, 8);
    // Kept: the same answers, and the thousands of others are not read.
    await ideas([102, 103, ...added.slice(0, 20)]);
    for (const [path, expected] of [[EXAMPLE, whole], [`${PLAYER}p_aaaab2`, midfielder]]) {
      const kept = await ask(path);
      assert.deepEqual([kept.status, kept.body, kept.statements.filter(all).length], [200, expected.body, 0]);
    }
    // Nine clubs are not found among them (a merged player, a club that left): all are looked through.
    await ideas([103, ...added.slice(0, 14)]);
    const short = await ask(EXAMPLE);
    assert.deepEqual([short.body, short.statements.filter(all).length], [whole.body, 1]);
    // Kept another day than the one in place (a worker of the previous Deploy wrote it): the same.
    await ideas([102, 103, ...added.slice(0, 20)], "2025-08-31");
    const old = await ask(EXAMPLE);
    assert.deepEqual([old.body, old.statements.filter(all).length], [whole.body, 1]);
    // A value read since: the order is the present one.
    await ideas([102, 103, ...added.slice(0, 20)]);
    await x("INSERT INTO core.player_market_values(player_id,valued_at,value_eur,source,as_of) VALUES (9343,'2025-09-01',90000000,'transfermarkt','2025-09-02')");
    const moved = await ask(EXAMPLE);
    assert.deepEqual([moved.body.player.name, moved.body.player.price, moved.body.ideas[0].name], ["Joueur 9343", 80, "Joueur 9340"]);
    // Even if nine clubs remain on yesterday's list, an outsider can overtake all of them.
    const saved = [102, 103, ...added.slice(0, 20)];
    const compare = async (change, name, shortlist) => {
      await ideas(shortlist);
      assert.equal((await ask(EXAMPLE)).statements.filter(all).length, 0);
      await x(change);
      const current = await ask(EXAMPLE);
      assert.equal(current.body.player.name, name);
      await x("UPDATE agg.signing_models SET payload = payload - 'ideas'");
      const full = await ask(EXAMPLE);
      assert.deepEqual(current.body, full.body);
      assert.equal(full.statements.filter(all).length, 1);
    };
    const rise = "INSERT INTO core.player_market_values(player_id,valued_at,value_eur,source,as_of) VALUES (9351,'2025-09-01',100000000,'transfermarkt','2025-09-02')";
    await compare(rise, "Joueur 9351", saved);
    await compare("UPDATE core.player_market_values SET value_eur=100 WHERE player_id=9351 AND valued_at='2025-09-01'", "Joueur 9343", [9351, ...saved]);
    await compare("UPDATE core.player_market_values SET value_eur=100000000 WHERE player_id=9351 AND valued_at='2025-09-01'", "Joueur 9351", saved);
    await compare("UPDATE agg.signing_players SET data=jsonb_set(data,'{league}','1') WHERE player_id=9351", "Joueur 9343", [9351, ...saved]);
    await compare("UPDATE agg.signing_players SET data=jsonb_set(data,'{league}','9301') WHERE player_id=9351", "Joueur 9351", saved);
    await compare("DELETE FROM core.player_market_values WHERE player_id=9351 AND valued_at='2025-09-01'", "Joueur 9343", [9351, ...saved]);
    await ideas(saved);
    const warm = await ask(EXAMPLE);
    assert.deepEqual([warm.body, warm.statements.filter(all).length], [moved.body, 0]);
    await x("UPDATE agg.signing_players SET data=data WHERE player_id=9351");
    await x("UPDATE core.players SET merged_into=merged_into WHERE id=9351");
    await x("UPDATE agg.signing_clubs SET data=data");
    assert.equal((await ask(EXAMPLE)).statements.filter(all).length, 0, "unchanged inputs must not disable the shortcut");
    // A price can be published while the daily job has first made a new
    // candidate eligible in a concurrent, still uncommitted transaction.
    const row = (await x("DELETE FROM agg.signing_players WHERE player_id=9351 RETURNING *")).rows[0];
    const writer = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
    await writer.connect();
    try {
      await x("BEGIN");
      await x("INSERT INTO agg.signing_players VALUES (9351,$1)", [row.data]);
      await ideas(saved);
      await writer.query("SET statement_timeout='2s'");
      await writer.query(rise);
      await x("COMMIT");
      assert.equal((await ask(EXAMPLE)).body.player.name, "Joueur 9351");
    } catch (error) {
      await x("ROLLBACK");
      throw error;
    } finally {
      await writer.end();
    }
  } finally {
    await x("UPDATE agg.signing_models SET payload = payload - 'ideas'");
    await x("DELETE FROM core.player_market_values WHERE player_id = ANY($1)", [added]);
    await x("DELETE FROM agg.signing_players WHERE player_id = ANY($1)", [added]);
    await db.end();
  }
});

test("the past arrivals shown are chosen before their names and pictures are read", { skip }, async () => {
  const db = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await db.connect();
  const ask = counting();
  // One row at a time, whatever the size of the tables: the loops over the pictures are the pictures looked for.
  for (const way of ["hashjoin", "mergejoin", "seqscan", "memoize"]) await db.query(`SET enable_${way} = off`);
  const pictures = async (statement, values) => {
    const { rows: [{ "QUERY PLAN": [{ Plan }] }] } = await db.query(`EXPLAIN (ANALYZE, FORMAT JSON) ${statement.replace(/\$(\d)/g, (_, i) => values[i - 1])}`);
    const read = (node) => (node["Relation Name"] === "assets" ? node["Actual Loops"] : 0) + (node.Plans ?? []).reduce((sum, child) => sum + read(child), 0);
    return read(Plan);
  };
  try {
    const named = (statement) => /api\.signing_arrivals/.test(statement);
    const near = await ask(`${PLAYER}p_aaaab3&club=t_aaaaa1`), past = await ask(`${PLAYER}p_aaaab3`);
    // The player's and each of the two clubs', for the arrivals shown alone.
    assert.deepEqual([near.body.near.length, await pictures(near.statements.find(named), [MODEL_ID, "'A'", 0, 0.8, 25, 1, true, 103])], [7, 3 * 7]);
    assert.equal(await pictures(past.statements.find(named), [MODEL_ID]), 3 * past.body.past.length);
  } finally {
    await db.end();
  }
});

test("before the first calculation there is nothing to show, and no error", { skip }, async () => {
  const db = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await db.connect();
  try { await db.query("DELETE FROM agg.signing_models"); } finally { await db.end(); }
  const ask = counting();
  assert.equal((await ask(EXAMPLE)).status, 404);
  assert.equal((await ask(`${PLAYER}p_aaaab3`)).status, 404);
});
