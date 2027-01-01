// Contract tests of /api/standings and /api/matchdays (support and catalogue reads of
// aws-app.js on main) on the seed of test/seed.py.
import { test } from "node:test";
import assert from "node:assert/strict";
import pg from "pg";
import { context, get, skip } from "./context.mjs";
import { standingsBody } from "../src/routes/reference.mjs";

test("standings: Agonetic's table when no official one is published", { skip }, async () => {
  const { response, body } = await get("/api/standings?competition=l_3FJFUl");
  assert.equal(response.status, 200);
  assert.match(response.headers.get("etag"), /^W\/"support-v1-/);
  assert.deepEqual(Object.keys(body).sort(), ["competition", "fetchedAt", "season", "source", "tables"]);
  assert.deepEqual([body.competition, body.season, body.source, body.fetchedAt], ["Ligue 1", "2025/2026", "Vega", "2025-09-20T11:00:00.000Z"]);
  assert.equal(body.tables.length, 1);
  assert.equal(body.tables[0].name, "Ligue 1");
  assert.deepEqual(body.tables[0].rows.map((r) => [r.id, r.position, r.points]), [
    ["t_aaaaa1", 1, 4], ["t_aaaaa3", 2, 4], ["t_aaaaa2", 3, 3], ["t_aaaaa4", 4, 2],
  ]);
  assert.deepEqual(body.tables[0].rows[0], {
    id: "t_aaaaa1", uefaId: "52747", imageUrl: "https://img.example/t1.png", name: "Olympique Été", wins: 1, draws: 1,
    losses: 1, played: 3, points: 4, goalsFor: 2, goalsAgainst: 1, difference: 1, position: 1,
  });
  assert.deepEqual((await get("/api/standings?competition=l_3FJFUl&season=2025/2026")).body, body);
  const again = await get("/api/standings?competition=l_3FJFUl", { "if-none-match": response.headers.get("etag") });
  assert.equal(again.response.status, 304);
  assert.equal((await get("/api/standings?competition=l_3FJFUl&season=2019/2020")).response.status, 404);
  assert.equal((await get("/api/standings?competition=bad")).response.status, 400);
  assert.equal((await get("/api/standings")).response.status, 400);
});

test("matchdays: round of each match", { skip }, async () => {
  const { response, body } = await get("/api/matchdays?competition=l_3FJFUl&season=2025/2026");
  assert.equal(response.status, 200);
  assert.deepEqual(body, { matches: { m_aaaaa1: { name: "1", playoff: false } } });
  assert.equal((await get("/api/matchdays?competition=l_3FJFUl")).response.status, 400); // both are required
  assert.equal((await get("/api/matchdays?competition=l_3FJFUl&season=2024/2025")).response.status, 404);
});

// Failure modes D1, D7: docs/audits/2026-12-24/FAILURE_MODES_LEAGUES_WITHOUT_TABLE.md. Cyprus, eight clubs: a double round-robin, then two groups.
test("standings: a league that splits, from its matches", { skip }, async () => {
  const db = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await db.connect();
  try {
    await db.query(`INSERT INTO core.countries(code) VALUES ('CYP') ON CONFLICT DO NOTHING;
      INSERT INTO core.competitions(id,name,country_code,kind) VALUES (286,'Cyprus First','CYP','league');
      INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label) VALUES (9286,286,2025,'2025-2026');
      INSERT INTO core.teams(id,name) SELECT 92860+g,'Cyprus '||g FROM generate_series(1,8) g;`);
    const games = [];
    for (const [n, start, offset] of [[8, 0, 0], [6, 14, 0], [2, 14, 6]]) {
      for (let leg = 0; leg < 2; leg += 1)
        for (let r = 0; r < n - 1; r += 1) {
          const order = [0, ...Array.from({ length: n - 1 }, (_, i) => 1 + ((i + r) % (n - 1)))];
          for (let i = 0; i < n / 2; i += 1) {
            const pair = [offset + order[i], offset + order[n - 1 - i]];
            games.push([start + leg * (n - 1) + r, ...(leg ? pair.reverse() : pair)]);
          }
        }
    }
    // The lower number wins, at home and away.
    for (const [week, h, a] of games)
      await db.query(
        `INSERT INTO core.matches(competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date)
         VALUES (9286,2025,'opta','finished',$1,$2,$3,$4,date '2025-08-01'+$5::int)`,
        [92861 + h, 92861 + a, h < a ? 2 : 0, h < a ? 0 : 2, week * 2],
      );
    await db.query("SELECT ops.refresh_editions()");
  } finally {
    await db.end();
  }
  const { response, body } = await get("/api/standings?competition=l_v0000286&season=2025-2026");
  assert.equal(response.status, 200);
  assert.deepEqual([body.source, body.format, body.season, body.competition], ["Vega", "split", "2025-2026", "Cyprus First"]);
  assert.deepEqual(body.tables.map((t) => [t.stage, t.name, t.rows.length]), [["playoffs", "Championship Round", 6], ["playoffs", "Relegation Round", 2], ["regular", "", 8]]);
  assert.deepEqual(Object.keys(body.tables[0].rows[0]).sort(), ["difference", "draws", "goalsAgainst", "goalsFor", "id", "imageUrl", "losses", "name", "played", "points", "position", "uefaId", "wins"]);
  assert.deepEqual(body.tables[0].rows.map((r) => r.name), ["Cyprus 1", "Cyprus 2", "Cyprus 3", "Cyprus 4", "Cyprus 5", "Cyprus 6"]);
  assert.deepEqual(body.tables[1].rows.map((r) => [r.position, r.name]), [[7, "Cyprus 7"], [8, "Cyprus 8"]]);
  assert.equal((await get("/api/standings?competition=l_v0000286&season=2019-2020")).response.status, 404);
  assert.equal((await get("/api/standings?competition=l_v0000286")).body.season, "2025-2026");
});

// docs/audits/2026-12-28/FAILURE_MODES_GROUP_TABLES.md, GT-1, GT-5, GT-11: Slovakia, twelve clubs, a double round-robin, then two groups of six.
test("standings: a finished season played in groups, from its matches, once none is missing", { skip }, async () => {
  const db = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await db.connect();
  const url = "/api/standings?competition=l_4MU9Yh&season=2025-2026";
  try {
    await db.query(`INSERT INTO core.countries(code) VALUES ('SVK') ON CONFLICT DO NOTHING;
      INSERT INTO core.competitions(id,name,country_code,kind) VALUES (9490,'1. liga','SVK','league');
      INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current) VALUES ('competition','pitchapi','l_4MU9Yh',9490,true);
      INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label) VALUES (9490,9490,2025,'2025-2026');
      INSERT INTO core.teams(id,name) SELECT 94900+g,'Slovak '||lpad(g::text,2,'0') FROM generate_series(1,12) g;
      INSERT INTO agg.standings(competition_season_id,team_id,position,played,won,drawn,lost,goals_for,goals_against,points)
        SELECT 9490,94900+g,g,32,12-g,0,20+g,20,20,3*(12-g) FROM generate_series(1,12) g;`);
    const pairs = (from, size) => Array.from({ length: size }, (_, h) => Array.from({ length: size }, (_, a) => [from + h, from + a])).flat().filter(([h, a]) => h !== a);
    const games = [...pairs(1, 12).map((p, i) => [i, ...p]), ...[...pairs(1, 6), ...pairs(7, 6)].map((p, i) => [150 + i, ...p])];
    // The lower number wins, at home and away.
    for (const [day, h, a] of games.slice(0, -1))
      await db.query(
        `INSERT INTO core.matches(competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date)
         VALUES (9490,2025,'pitchapi','finished',$1,$2,$3,$4,date '2025-07-01'+$5::int)`,
        [94900 + h, 94900 + a, h < a ? 2 : 0, h < a ? 0 : 2, day],
      );
    await db.query("SELECT ops.refresh_editions()");
    const before = (await get(url)).body;
    assert.deepEqual([before.source, before.format, before.tables.map((t) => [t.name, t.rows.length])], ["Vega", undefined, [["1. liga", 12]]], "one match is missing");
    const [day, h, a] = games.at(-1);
    await db.query(
      `INSERT INTO core.matches(competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date)
       VALUES (9490,2025,'pitchapi','finished',$1,$2,0,2,date '2025-07-01'+$3::int)`,
      [94900 + h, 94900 + a, day],
    );
    await db.query("SELECT ops.refresh_editions()");
  } finally {
    await db.end();
  }
  const { response, body } = await get(url);
  assert.equal(response.status, 200);
  assert.deepEqual([body.source, body.format, body.season, body.competition], ["Vega", "split", "2025-2026", "1. liga"]);
  assert.deepEqual(body.tables.map((t) => [t.stage, t.name, t.rows.length]), [["playoffs", "Championship Round", 6], ["playoffs", "Relegation Round", 6], ["regular", "", 12]]);
  assert.deepEqual(body.tables[1].rows.map((r) => [r.position, r.name, r.played]).at(0), [7, "Slovak 07", 32]);
  const snapshot = await get("/api/cup-snapshot?kind=standings&competition=l_4MU9Yh&season=2025-2026");
  assert.equal(snapshot.response.status, 200);
  assert.deepEqual(snapshot.body.tables, body.tables);
  assert.equal((await get("/api/standings?competition=l_4MU9Yh&season=2019-2020")).response.status, 404);
});

// Malta before the groups. Two seasons, 36 leagues and 66 matches per edition.
// A season marked current and a later one without a result must both lose to the latest with a result.
// The older season has tied scores and names. Insert the same-day games in reverse order.
test("standings: a split table reads the matches of one edition only", { skip }, async () => {
  const db = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await db.connect();
  try {
    await db.query(`INSERT INTO core.seasons(id,label) VALUES (2024,'2024/2025'),(2026,'2026/2027') ON CONFLICT DO NOTHING;
      INSERT INTO core.competitions(id,name,kind) SELECT 310+i,'League '||i,'league' FROM generate_series(0,35) i;
      INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label,is_current)
        SELECT 31000+i*10+y-2024,310+i,y,'Malta '||y,y=2024 FROM generate_series(0,35) i,generate_series(2024,2025) y;
      INSERT INTO core.teams(id,name) SELECT 31000+i,'Same name' FROM generate_series(1,12) i;
      INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date)
        SELECT e.id*200+h*12+a,e.id,e.season_id,'opta','finished',31000+h,31000+a,e.season_id-2024,0,make_date(e.season_id,9,1)
        FROM core.competition_seasons e,generate_series(1,12) h,generate_series(1,12) a
        WHERE e.id BETWEEN 31000 AND 31351 AND h<a ORDER BY e.id DESC,h DESC,a DESC;
      INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label) VALUES (31002,310,2026,'Malta 2026');
      INSERT INTO core.matches(competition_season_id,season_id,source,status,home_team_id,away_team_id,match_date)
        VALUES (31002,2026,'opta','not_started',31001,31002,'2026-09-01');
      SELECT ops.refresh_editions();
      ANALYZE core.matches; ANALYZE core.competitions; ANALYZE core.competition_seasons; ANALYZE agg.editions;`);
    const versions = async () => (await db.query("SELECT id,xmin,updated_at FROM core.matches WHERE competition_season_id IN (31000,31001) ORDER BY id")).rows;
    const before = await versions();
    for (const [season, edition] of [[undefined, 31001], ["2025/2026", 31001], ["Malta 2024", 31000]]) {
      const sent = [];
      const read = (...args) => (sent.push(args), context.reader.read(...args));
      const body = await standingsBody(read, "l_v0000310", season);
      assert.equal(sent.length, 1);
      assert.equal(body.season, season ?? "Malta 2025");
      assert.deepEqual(body.tables[0].rows.map((r) => r.id), Array.from({ length: 12 }, (_, i) => `t_v00${31001 + i}`));
      assert.equal(body.tables[0].rows[0].points, edition === 31001 ? 33 : 11);
      const [[sql, values, options]] = sent;
      const diff = await context.reader.read(`WITH actual AS (${sql}), expected AS (
        SELECT e.season,e.native_label,e.league_name,f.id,f.day::text,f.status,f.home_team_id,f.home_internal_id,f.home_name,f.home_image_url,f.score_home,
          f.away_team_id,f.away_internal_id,f.away_name,f.away_image_url,f.score_away,f.round_name,f.has_playoff
        FROM api.editions e JOIN api.edition_keys k USING (competition_season_id)
        JOIN api.fixtures f USING (season_id,competition_season_id)
        WHERE e.competition_season_id=$3 AND f.day IS NOT NULL AND f.home_team_id IS NOT NULL AND f.away_team_id IS NOT NULL)
        (TABLE actual EXCEPT ALL TABLE expected) UNION ALL (TABLE expected EXCEPT ALL TABLE actual)`, [...values, edition], options);
      assert.deepEqual(diff, []);
      const [report] = await context.reader.read("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, values, options);
      const { Plan: plan } = report["QUERY PLAN"][0];
      assert.equal(plan["Temp Written Blocks"], 0);
      const walk = (n) => [n, ...(n.Plans ?? []).flatMap(walk)];
      const scans = walk(plan).filter((n) => n["Relation Name"] === "matches");
      const visited = scans.reduce((sum, n) => sum + (n["Actual Rows"] + (n["Rows Removed by Filter"] ?? 0)) * n["Actual Loops"], 0);
      assert.equal(visited, 66, "one edition, including rows filtered out by the scan");
    }
    assert.deepEqual(await versions(), before);
  } finally {
    await db.end();
  }
});
