// A season page has the whole edition's clubs, including ones whose first match comes later.
// Counting collected fixtures once per club used to scan the entire season for each of them.
import assert from "node:assert/strict";
import { test } from "node:test";
import pg from "pg";
import { createHandler } from "../src/handler.mjs";
import { context, skip } from "./context.mjs";
import { decodePartition } from "../../../dashboard/frontend/src/season_data.js";

const previous = `SELECT k.public_id AS id,k.name,k.image_url,k.country,
  (SELECT count(*)::int FROM api.fixtures x JOIN api.match_detail_state d ON d.season_id=x.season_id AND d.match_id=x.match_id
    WHERE (x.home_internal_id=k.team_id OR x.away_internal_id=k.team_id) AND d.detail_collected
      AND x.season_id=$1::smallint AND x.competition_season_id=$2::int AND d.season_id=$1::smallint) sample_matches
  FROM api.team_keys k WHERE k.team_id IN (
    SELECT home_internal_id FROM api.fixtures x WHERE x.season_id=$1::smallint AND x.competition_season_id=$2::int
    UNION SELECT away_internal_id FROM api.fixtures x WHERE x.season_id=$1::smallint AND x.competition_season_id=$2::int)`;

test("edition-wide teams and collected counts without a season scan per club", { skip }, async (t) => {
  const owner = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await owner.connect();
  t.after(() => owner.end());
  await owner.query(`
    INSERT INTO core.competitions(id,name,kind) SELECT i,'League '||i,'league' FROM generate_series(8100,8123) i;
    INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label)
      SELECT i,i,2025,'2025/2026' FROM generate_series(8100,8123) i;
    INSERT INTO core.teams(id,name) SELECT i,'Étoile '||(i%10) FROM generate_series(51000,51479) i;
    INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,match_date)
      SELECT 100000+i*380+j,8100+i,2025,'pitchapi','finished',51000+i*20+j%20,51000+i*20+(j+1+j/20)%20,date '2025-08-01'+j/10
      FROM generate_series(0,23) i CROSS JOIN generate_series(0,379) j;
    INSERT INTO core.match_coverage(season_id,match_id,lineups)
      SELECT season_id,id,'ok' FROM core.matches WHERE id BETWEEN 100000 AND 109119;
    -- One team twice in a fixture counts once. An unknown side never hides the other.
    -- A club with no collected match still belongs. A registered nonparticipant does not.
    INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id) VALUES
      (110000,8100,2025,'pitchapi','finished',1,1),
      (110001,8100,2025,'pitchapi','finished',NULL,2),
      (110002,8100,2025,'pitchapi','not_started',3,NULL);
    INSERT INTO core.match_coverage(season_id,match_id,events) VALUES (2025,110000,'ok'),(2025,110001,'ok');
    INSERT INTO core.team_seasons(team_id,competition_season_id) VALUES (4,8100);
    SELECT ops.refresh_editions(ARRAY[8100]);
    ANALYZE core.matches,core.match_coverage,core.teams,core.competitions,core.competition_seasons,core.provider_ids;
  `);
  const versions = async () => (await owner.query(`
    SELECT 'matches',xmin::text,max(updated_at),count(*) FROM core.matches GROUP BY xmin
    UNION ALL SELECT 'coverage',xmin::text,max(updated_at),count(*) FROM core.match_coverage GROUP BY xmin ORDER BY 1,2`)).rows;
  const before = await versions();
  const calls = [];
  const handle = createHandler({
    read: (sql, args, opts) => (calls.push({ sql, args }), context.reader.read(sql, args, opts)),
    versions: { strict: true },
  });
  const url = "https://api.test/api/seasons/partition?season=2025%2F2026&league=l_v0008100&limit=2&format=columns";
  const first = await handle(new Request(url));
  assert.equal(first.status, 200);
  assert.equal(calls.length, 2);
  const body = await first.text();
  const { data, pagination } = JSON.parse(body);
  const teams = decodePartition(data).teams;
  assert.equal(teams.length, 23);
  assert.deepEqual(teams.slice(0, 3).map((team) => [team.id, team.sampleMatches]), [
    ["t_aaaaa1", 1], ["t_aaaaa2", 1], ["t_aaaaa3", 0],
  ]);
  assert.ok(teams.slice(3).every((team) => team.sampleMatches === 38));
  assert.equal(await (await handle(new Request(url))).text(), body);
  assert.ok(pagination.nextCursor);
  const next = await handle(new Request(url + "&cursor=" + pagination.nextCursor));
  assert.equal(next.status, 200);
  assert.deepEqual(decodePartition((await next.json()).data).teams, teams);
  assert.deepEqual(await versions(), before);

  const { sql, args } = calls[1];
  const diff = await context.reader.read(`WITH expected AS (SELECT to_jsonb(t) FROM (${previous}) t),
    actual AS (SELECT jsonb_array_elements(teams::jsonb) FROM (${sql}) page)
    (TABLE expected EXCEPT ALL TABLE actual) UNION ALL (TABLE actual EXCEPT ALL TABLE expected)`, args);
  assert.deepEqual(diff, []);
  const [result] = await context.reader.read("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, args);
  const { Plan } = result["QUERY PLAN"][0];
  assert.equal(Plan["Temp Written Blocks"] + Plan["Temp Read Blocks"], 0);
  const walk = (n) => [n, ...(n.Plans || []).flatMap(walk)];
  const scans = walk(Plan).filter((n) => n["Actual Loops"] && n["Relation Name"]);
  for (const n of scans.filter((n) => /_(?:s\d{4}|archive)$/.test(n["Relation Name"])))
    assert.ok(n["Relation Name"].endsWith("_s2025"), n["Relation Name"]);
  // Allow the planner to read a small relation whole, but never once per team.
  for (const table of ["matches", "match_coverage_s2025"]) {
    const rows = scans.filter((n) => n["Relation Name"] === table)
      .reduce((sum, n) => sum + n["Actual Loops"] * (n["Actual Rows"] + (n["Rows Removed by Filter"] || 0)), 0);
    assert.ok(rows < 3 * 24 * 380, `${table}: ${rows} rows visited`);
  }
});
