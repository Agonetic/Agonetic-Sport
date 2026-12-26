// A player's page compares him with the players of his role in thirty clubs of his level (detail=profile, whole, group, teams).
// To place these clubs' 890 players and keep 211 of them, the read asked each one's rows by his id, all over the disk: 1.3 s
// for a season not in memory (production, 26 December 2026). It walks the scope in the covering indexes instead (215, 217),
// and reads the rows of the players kept alone; the public id of a match, that a profile does not carry, is not read.
import { before, after, test } from "node:test";
import assert from "node:assert/strict";
import pg from "pg";
import { context, get, skip, vacuum } from "./context.mjs";
import { resolveEditions } from "../src/publication.mjs";
import { parsePlayerRead, playerRollupQuery } from "../src/routes/players.mjs";

const LEAGUE = "l_3FJFUl", CLUBS = 300, PLAYERS = 9000, ASKED = 30;
const TEAMS = Array.from({ length: ASKED }, (_, i) => `t_v${String(70001 + i * 7).padStart(7, "0")}`);
const ADDRESS = `season=2025/2026&leagues=${LEAGUE}&detail=profile&whole=1&basis=total&sort=name&direction=asc&minutes=0&minTotalMinutes=450&group=G`;
let owner;

before(async () => {
  if (skip) return;
  owner = new pg.Client(process.env.VEGA_V2_API_NODE_TEST_DSN);
  await owner.connect();
  // Thirty players a club, three of them keepers, a third under the minutes asked; stored in no order of theirs, as the calculator
  // leaves them. One keeper in fifty never played: his line is that of the bench.
  await owner.query(`
    INSERT INTO core.teams(id,name) SELECT 70000+i,'Club '||i FROM generate_series(1,${CLUBS}) i;
    INSERT INTO core.players(id,name) SELECT 700000+i,'Player '||lpad(i::text,5,'0') FROM generate_series(1,${PLAYERS}) i;
    INSERT INTO agg.player_list_editions
      SELECT b.* FROM agg.player_list_editions r CROSS JOIN generate_series(1,${PLAYERS}) i
      CROSS JOIN LATERAL jsonb_populate_record(r,jsonb_build_object('player_id',700000+i,'total_minutes',CASE WHEN i%3=0 THEN 90 ELSE 900+i%7 END,
        'identity_team_id',70001+i%${CLUBS},'latest_team_id',70001+i%${CLUBS},'identity_position',11)) b
      WHERE r.competition_season_id=1 AND r.player_id=101 ORDER BY md5(i::text);
    INSERT INTO agg.player_list_teams(competition_season_id,player_id,team_id,season_id,first_order)
      SELECT 1,700000+i,70001+i%${CLUBS},2025,1 FROM generate_series(1,${PLAYERS}) i ORDER BY md5(i::text);
    INSERT INTO agg.player_list_positions(competition_season_id,player_id,position_number,season_id,minutes,first_order)
      SELECT 1,700000+i,CASE WHEN (i/${CLUBS})%10=0 THEN 11 ELSE 31+(i/${CLUBS})%10 END,2025,900,1 FROM generate_series(1,${PLAYERS}) i WHERE i%50<>1 ORDER BY md5(i::text)`);
  for (const table of ["core.players", "core.teams", "agg.player_list_editions", "agg.player_list_teams", "agg.player_list_positions"]) await vacuum(owner, table);
});
after(() => owner?.end());

test("a comparison with thirty clubs gives the whole group's profiles, those of these clubs alone", { skip }, async () => {
  const { response, body } = await get(`/api/read/players?${ADDRESS}&teams=${TEAMS.join(",")}`);
  assert.equal(response.status, 200);
  const { body: whole } = await get(`/api/read/players?${ADDRESS}`);
  const expected = whole.data.players.filter(({ profile }) => profile.teamIds.some((id) => TEAMS.includes(id)));
  assert.ok(expected.length >= 60 && whole.data.players.length > 5 * expected.length, `${expected.length} of ${whole.data.players.length}`);
  assert.deepEqual(body.data.players, expected);
  assert.equal(body.pagination.total, expected.length);
  assert.ok(expected.every(({ profile }) => TEAMS.includes(profile.identity.teamId) && TEAMS.includes(profile.latest.teamId)));
});

test("a comparison walks its competitions once: only the players it keeps are looked up one by one", { skip }, async () => {
  const params = new URLSearchParams(`${ADDRESS}&teams=${TEAMS.join(",")}`), filters = parsePlayerRead(params);
  const editions = await resolveEditions(context.reader.read, filters.scope);
  const { sql, values } = playerRollupQuery(filters, params, editions);
  await owner.query("BEGIN; SET LOCAL ROLE vega_read; SET LOCAL jit=off; SET LOCAL work_mem='4MB'; SET LOCAL random_page_cost=1.1; SET LOCAL max_parallel_workers_per_gather=0");
  try {
    const { Plan: plan } = (await owner.query(`EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) ${sql}`, values)).rows[0]["QUERY PLAN"][0];
    const nodes = [], walk = (node) => (nodes.push(node), (node.Plans ?? []).forEach(walk));
    walk(plan);
    const kept = (await owner.query(sql, values)).rows[0].total;
    for (const table of ["player_list_editions", "player_list_positions"]) {
      const lookups = nodes.filter((n) => n["Relation Name"] === table).reduce((sum, n) => sum + (n["Actual Loops"] > 1 ? n["Actual Loops"] : 0), 0);
      assert.ok(lookups <= 2 * kept, `${table}: ${lookups} lookups for ${kept} players kept`);
    }
    assert.ok(!nodes.some((n) => n["Relation Name"] === "matches"), "a profile names no match");
    assert.equal(plan["Temp Written Blocks"], 0);
  } finally {
    await owner.query("ROLLBACK");
  }
});
