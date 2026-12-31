/** Drive the calendar's standings request on a long league, withheld editions and historic seasons. */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { after, before, test } from "node:test";
import pg from "pg";
import { context, skip } from "./context.mjs";
import { createReader } from "../src/db.mjs";
import { createHandler } from "../src/handler.mjs";
import { addEdition, drawnLeagues, FORMER_STANDINGS } from "./standings-bounded.mjs";

const LONG = "l_v0004000";
let owner, reader;
before(async () => {
  if (skip) return;
  owner = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await owner.connect();
  // Match the production reader's planner settings for these connections only.
  class ReadPool extends pg.Pool {
    constructor(config) {
      super({ ...config, options: config.options + " -c random_page_cost=1.1 -c work_mem=4MB" });
    }
  }
  for (const statement of readFileSync(new URL("./standings-bounded.sql", import.meta.url), "utf8").split(/;\s*\n/).filter((s) => s.trim()))
    await owner.query(statement);
  reader = createReader(process.env.VEGA_V2_API_NODE_TEST_DSN, { role: "vega_read", max: 1, Pool: ReadPool });
});
after(() => Promise.all([owner?.end(), reader?.end()]));

/** The real entry, and the statements it sent. */
async function ask(competition, season) {
  const sent = [];
  const read = (sql, values, options) => (sent.push({ sql, values, options }), reader.read(sql, values, options));
  const query = new URLSearchParams({ competition, ...(season && { season }) });
  const response = await createHandler({ read, clock: () => context.now, versions: { strict: true } })(new Request(`https://api.test/api/standings?${query}`));
  return { status: response.status, body: await response.json(), sent };
}
const nodes = (n) => [n, ...(n.Plans ?? []).flatMap(nodes)];
async function cost({ sql, values, options }) {
  const [row] = await reader.read("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, values, options);
  const { Plan: plan } = row["QUERY PLAN"][0], rows = {};
  for (const n of nodes(plan))
    if (n["Relation Name"]) rows[n["Relation Name"]] = (rows[n["Relation Name"]] ?? 0) + n["Actual Loops"] * (n["Actual Rows"] + (n["Rows Removed by Filter"] ?? 0));
  return {
    blocks: plan["Shared Hit Blocks"] + plan["Shared Read Blocks"],
    temp: plan["Temp Written Blocks"],
    tables: (rows.standings_official ?? 0) + (rows.standings ?? 0),
    editions: rows.competition_seasons ?? 0,
  };
}

test("A missing league reads no editions or standings", { skip }, async () => {
  const { status, sent } = await ask("l_v0007999");
  assert.equal(status, 404);
  const result = await cost(sent[0]);
  assert.equal(result.editions, 0);
  assert.equal(result.tables, 0);
  assert.equal(result.temp, 0);
});

test("A mixed edition reads the two tables once apiece, including on an older season", { skip }, async () => {
  for (const season of [null, "2007 Wide"]) {
    const { status, body, sent } = await ask(LONG, season);
    assert.equal(status, 200);
    assert.equal(body.source, "SportScore");
    const plan = await cost(sent[0]);
    assert.equal(plan.temp, 0);
    assert.equal(plan.tables, body.tables[0].rows.length * 2, "one official and one calculated row per club");
  }
});

test("The standings request reuses one statement across editions and still sees a change", { skip }, async () => {
  const { sent, body } = await ask(LONG);
  const sql = sent[0].sql;
  const plans = () => reader.read(
    "SELECT generic_plans::int AS uses,custom_plans::int AS built FROM pg_prepared_statements WHERE statement=$1", [sql],
  );
  const [before] = await plans();
  assert.ok(before?.uses > 0);
  const other = await ask(LONG, "2007 Wide");
  assert.equal(other.body.season, "2007 Wide");
  await owner.query("UPDATE core.standings_official SET points=points+1 WHERE competition_season_id=400000");
  try {
    const next = await ask(LONG);
    assert.equal(next.body.tables[0].rows[0].points, body.tables[0].rows[0].points + 1);
    assert.deepEqual(await plans(), [{ uses: before.uses + 2, built: 0 }]);
  } finally {
    await owner.query("UPDATE core.standings_official SET points=points-1 WHERE competition_season_id=400000");
  }
});

// SB1 ----------------------------------------------------------------------------------------------------------------
// Each state is set over the last one, for every season of the league.
const WIDE = "competition_season_id>=400000";
const STATES = [
  ["both tables agree", "SELECT 1", "SportScore", "2026 Wide"],
  ["a result overtook the official table", `UPDATE core.standings_official SET played=played-1,basis=ARRAY[played-1,won,drawn,lost,goals_for,goals_against]::smallint[] WHERE ${WIDE}`, "Vega", "2026 Wide"],
  ["the official table, observed without its results, differs by goals",
    `UPDATE core.standings_official SET played=played+1,goals_for=goals_for+1,basis=NULL,as_of='2028-01-01' WHERE ${WIDE}`, "SportScore", "2026 Wide"],
  ["the current season has begun without a table", `DELETE FROM core.standings_official WHERE competition_season_id%100=0 AND ${WIDE}; DELETE FROM agg.standings WHERE competition_season_id%100=0 AND ${WIDE}`, "SportScore", "2025 Wide"],
  ["no season is said current", `UPDATE core.competition_seasons SET is_current=false WHERE id>=400000`, "SportScore", "2025 Wide"],
];
for (const [name, change, source, season] of STATES)
  test(`SB1: ${name}: one season's table is built, not forty`, { skip }, async () => {
    await owner.query(change);
    await owner.query("VACUUM ANALYZE core.standings_official");
    await owner.query("VACUUM ANALYZE agg.standings");
    const { status, body, sent } = await ask(LONG);
    assert.equal(status, 200);
    assert.deepEqual([body.source, body.season, body.tables[0].rows.length], [source, season, 20]);
    const chosen = await cost(sent[0]);
    const named = await cost((await ask(LONG, season)).sent[0]);
    assert.equal(chosen.temp, 0);
    // At most the league's forty editions and the first few candidates.
    assert.ok(chosen.editions <= 45, `${chosen.editions} editions read for one league`);
    assert.ok(chosen.blocks <= 3 * named.blocks, `${chosen.blocks} blocks to choose and read a season, ${named.blocks} for the same one named`);
    assert.ok(chosen.tables <= 3 * named.tables, `${chosen.tables} rows of tables, ${named.tables} for the same season named`);
  });

// SB2 ----------------------------------------------------------------------------------------------------------------
/** What the two statements give, through the driver (rows and order), then compared in the base both ways, as stored. */
async function same({ sql, values, options }, [competition, season], message) {
  const wanted = await reader.read(FORMER_STANDINGS, [competition, season]);
  assert.deepEqual(await reader.read(sql, values, options), wanted, message);
  const diff = await reader.read(`WITH now AS (${sql}), former AS (${FORMER_STANDINGS})
    (TABLE now EXCEPT ALL TABLE former) UNION ALL (TABLE former EXCEPT ALL TABLE now)`, [competition, season]);
  assert.deepEqual(diff, [], message);
  return wanted.length;
}
test("SB2, SB4: the former statement's rows and order, both ways, over drawn leagues", { skip }, async () => {
  let served = 0, empty = 0;
  for (const league of await drawnLeagues(owner)) {
    const { sent } = await ask(league.id);
    (await same(sent[0], [league.id, null], JSON.stringify(league))) ? served++ : empty++;
    for (const { year, label } of league.editions.slice(-1))
      for (const season of [`${year}/${year + 1}`, label].filter(Boolean)) await same((await ask(league.id, season)).sent[0], [league.id, season], `${season} of ${JSON.stringify(league)}`);
  }
  assert.ok(served > 40 && empty > 10, `${served} leagues with a table, ${empty} without`);
});

// SB3 ----------------------------------------------------------------------------------------------------------------
// The answer each case must give: null for none (404), else [source, season]. The newest season first.
const CASES = [
  ["no season has a table", [{ current: true }, {}], null],
  ["the current season has none yet: the last one that has", [{ current: true }, { table: "both" }, { table: "both" }], ["SportScore", "2025"]],
  ["the current season is withdrawn, its matches cancelled", [{ current: true, status: "canceled" }, { table: "vega" }], ["Vega", "2025"]],
  ["the current season's ranks contradict themselves: nothing, not the season before", [{ current: true, table: "contradictory" }, { table: "both" }], null],
  ["the same with Agonetic's own table", [{ current: true, table: "contradictory and vega" }, { table: "both" }], ["Vega", "2026"]],
  ["an older season is the current one", [{ table: "both" }, { current: true, table: "vega" }], ["Vega", "2025"]],
  ["two are said current: the newest", [{ current: true, table: "vega" }, { current: true, table: "both" }], ["Vega", "2026"]],
  ["none is said current: the newest", [{ current: null, table: "vega" }, { current: false, table: "both" }], ["Vega", "2026"]],
  ["the current one is a cup's, not in the calendars", [{ table: "both" }, { current: true, kind: "cup", table: "vega" }], ["Vega", "2025"]],
  ["a newer archive that is not current", [{ kind: "archive", table: "vega" }, { current: true, table: "both" }], ["SportScore", "2025"]],
  ["the current one has a table and no match", [{ table: "both" }, { current: true, kind: "without a match", table: "official" }], ["SportScore", "2025"]],
  ["an archive withheld and current", [{ kind: "archive", current: true, table: "contradictory" }, { table: "both" }], null],
];
test("SB3: the season served, case by case", { skip }, async () => {
  for (const [i, [, seasons]] of CASES.entries()) {
    await owner.query("INSERT INTO core.competitions(id,name,kind) VALUES ($1,$2,'league')", [7000 + i, `Case ${i}`]);
    for (const [s, state] of seasons.entries()) await addEdition(owner, { league: 7000 + i, id: 700000 + i * 10 + s, year: 2026 - s, ...state });
  }
  await owner.query("INSERT INTO core.competitions(id,name,kind) VALUES (7100,'No season','league')");
  await owner.query("SELECT ops.refresh_editions()");
  for (const [i, [name, , wanted]] of CASES.entries()) {
    const { status, body, sent } = await ask(`l_v000${7000 + i}`);
    assert.deepEqual(status === 200 ? [body.source, body.season] : status, wanted ?? 404, name);
    await same(sent[0], [`l_v000${7000 + i}`, null], name);
  }
  for (const nobody of ["l_v0007100", "l_v0007999"]) assert.equal((await ask(nobody)).status, 404);
});

test("SB3: J1's reviewed season is withheld, never replaced by the one before", { skip }, async () => {
  const { rows: [known] } = await owner.query("SELECT api.internal_id('competition','l_2ApGa4') id");
  if (known.id == null) {
    await owner.query("INSERT INTO core.competitions(id,name,kind) VALUES (7200,'J1','league')");
    await owner.query("INSERT INTO core.provider_ids(entity_type,provider,entity_id,provider_key) VALUES ('competition','pitchapi',7200,'l_2ApGa4')");
  }
  const league = known.id ?? 7200;
  await addEdition(owner, { league, id: 720000, year: 2027, current: true, table: "both" });
  await addEdition(owner, { league, id: 720001, year: 2026, table: "both" });
  await owner.query("SELECT ops.refresh_editions()");
  const { status, sent } = await ask("l_2ApGa4");
  assert.equal(status, 404);
  await same(sent[0], ["l_2ApGa4", null]);
  assert.equal((await ask("l_2ApGa4", "2026")).status, 200);
});

test("SB3: the phases come in the site's order; a league that splits is worked out from its matches", { skip }, async () => {
  await owner.query("INSERT INTO core.competitions(id,name,kind) VALUES (7300,'Phases','league')");
  await addEdition(owner, { league: 7300, id: 730000, year: 2026, current: true, table: "phases" });
  await owner.query("SELECT ops.refresh_editions()");
  for (const season of [undefined, "2026/2027"]) {
    const { body } = await ask("l_v0007300", season);
    assert.deepEqual(body.tables.map((t) => [t.stage, t.name, t.rows.length]), [["playoffs", "Championship round", 2], ["playoffs", "Relegation round", 2], ["regular", "", 4]]);
  }
  const split = await ask("l_v0000286");
  assert.ok(split.sent.every(({ sql }) => !sql.includes("api.standing_rows")));
});

test("SB4: a named season reads one season's table, and only what /api/cup-snapshot declares", { skip }, async () => {
  const response = await createHandler({ read: reader.read, clock: () => context.now, versions: { strict: true } })(
    new Request(`https://api.test/api/cup-snapshot?${new URLSearchParams({ kind: "standings", competition: "l_v0007300", season: "2026/2027" })}`));
  assert.equal(response.status, 200);
  const first = (await ask(LONG, "1990/1991")).sent[0];
  assert.ok(!first.sql.includes("api.editions"));
  const { temp, tables } = await cost(first);
  assert.equal(temp, 0);
  assert.ok(tables <= 1000, `${tables} rows of tables`);
});
