// The homes kept ready (agg.home_snapshots, migration 270; docs/audits/2026-12-25/FAILURE_MODES_HOME_READ.md, sections B and
// C; HR-C8, the season's change, is in home-calendar-year.test.mjs): a kept home is the live answer byte for byte, served while it is current, and it never
// replaces, delays nor breaks the live read of any other home.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import pg from "pg";
import { API_ORIGIN } from "../../../dashboard/frontend/src/api-origin.js";
import { createHandler } from "../src/handler.mjs";
import { createHomeReadRoute, homeScopeKey } from "../src/routes/home.mjs";
import { createHomeSnapshotRoute, homeSnapshotScopes, pastSeasons } from "../src/routes/home-snapshots.mjs";
import { summaryKey, summaryVersion } from "../src/routes/europe.mjs";
import { parseReadScope } from "../src/publication.mjs";
import { context, get, skip } from "./context.mjs";

const KEY = "clé de test";
const LIVE = "/*vega:v2:home*/";
const MINUTE = 60_000;
const BACKEND = fileURLToPath(new URL("../..", import.meta.url));

async function asOwner(run) {
  const client = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await client.connect();
  try {
    return await run(client);
  } finally {
    await client.end();
  }
}
/** What the worker does of the API's answers (backend/vega/home_snapshots.py, write), as the calculator's role. */
function keep(...answers) {
  const script = `
import json, sys
sys.path[:0] = [sys.argv[1]]
from vega import home_snapshots
from vega.store import connect_local
db = connect_local(sys.argv[2])
db.autocommit = True
db.execute("SET ROLE vega_calc")
print(json.dumps([home_snapshots.write(db, answer) for answer in json.load(sys.stdin)]))
`;
  const done = spawnSync("python3", ["-c", script, BACKEND, process.env.VEGA_V2_API_NODE_TEST_DSN], { encoding: "utf8", input: JSON.stringify(answers) });
  assert.equal(done.status, 0, done.stderr);
  return JSON.parse(done.stdout);
}
const clear = () => asOwner((client) => client.query("TRUNCATE agg.home_snapshots"));
const publish = (season) =>
  asOwner((client) => client.query("UPDATE agg.editions SET finished_count=finished_count+1 WHERE competition_season_id=(SELECT min(competition_season_id) FROM api.editions WHERE season=$1)", [season]));
const timedOut = () => Object.assign(new Error("canceling statement due to statement timeout"), { code: "57014" });

/** A handler with the status page's key, its statements and log lines kept. `fails`: the live read runs into its limit. */
function counted({ now = () => context.now, fails = () => false, beforeRead } = {}) {
  const statements = [],
    lines = [];
  const handle = createHandler({
    read: async (sql, ...rest) => {
      statements.push(sql);
      if (sql.includes(LIVE) && fails()) throw timedOut();
      if (beforeRead) await beforeRead(sql);
      return context.reader.read(sql, ...rest);
    },
    clock: now, opsKey: KEY, mediaBase: "https://media.test/", log: (line) => lines.push(JSON.parse(line)),
  });
  return async (path, headers = {}, method = "GET") => {
    statements.length = lines.length = 0;
    const response = await handle(new Request("https://api.test" + path, { headers, method }));
    return {
      status: response.status, etag: response.headers.get("etag"), cache: response.headers.get("cache-control"), source: response.headers.get("x-vega-home"),
      text: await response.text(), live: statements.some((sql) => sql.includes(LIVE)), statements: [...statements], line: lines.at(-1),
    };
  };
}
const ops = async (ask, n) => {
  const answer = await ask(`/api/ops/home-snapshots/${n}`, { "x-vega-ops-key": KEY });
  assert.equal(answer.status, 200, answer.text);
  return JSON.parse(answer.text);
};
const pathOf = ({ scope, archive }) => `/api/read/home?season=${scope.season}&leagues=${scope.leagueIds?.join(",") ?? "all"}${archive ? "&archive=1" : ""}`;
const scopesNow = async () => homeSnapshotScopes((await get("/api/dashboard/manifest")).body);
async function muted(run) {
  const { error } = console,
    said = [];
  console.error = (...words) => said.push(words.join(" "));
  try {
    return [await run(), said];
  } finally {
    console.error = error;
  }
}

test("HR-B1 the four homes the site opens on, under the key its own requests give", () => {
  const seasons = ["2027/2028", "2026/2027", "2025/2026", "2024/2025"].map((id) => ({ id, chunks: [] }));
  const scopes = homeSnapshotScopes({ defaultSeason: "2026/2027", seasons, competitions: [{ id: "l_Coupe1", name: "Coupe de France", country: "FRA" }] });
  assert.deepEqual(scopes.map((s) => [s.scope.season, s.scope.leagueIds?.length ?? "all", s.archive]), [["2026/2027", "all", false], ["2026/2027", 11, false], ["2025/2026", "all", true], ["2025/2026", 11, true]]);
  for (const filters of scopes) {
    // The site names the competitions in its own order (home-bootstrap.js).
    const leagues = filters.scope.leagueIds ? [...filters.scope.leagueIds].reverse().join(",") : "all";
    const asked = parseReadScope(new URLSearchParams({ season: filters.scope.season, leagues }));
    assert.equal(homeScopeKey({ scope: asked, archive: filters.archive }), homeScopeKey(filters));
  }
  assert.equal(new Set(scopes.map(homeScopeKey)).size, 4);
  assert.deepEqual(homeSnapshotScopes({ defaultSeason: null, seasons: [] }), []);
  assert.equal(homeSnapshotScopes({ defaultSeason: "2026/2027", seasons: seasons.slice(1, 2) }).length, 2);
});

test("HR-B2 behind the status page's key alone, never cached, and nothing is read without it", { skip }, async () => {
  const ask = counted();
  for (const headers of [{}, { "x-vega-ops-key": "autre" }]) {
    const refused = await ask("/api/ops/home-snapshots/0", headers);
    assert.deepEqual([refused.status, refused.statements.length], [401, 0]);
  }
  assert.equal((await context.handle(new Request("https://api.test/api/ops/home-snapshots/0", { headers: { "x-vega-ops-key": KEY } }))).status, 404, "no key configured, no route");
  for (const path of ["/api/ops/home-snapshots/5", "/api/ops/home-snapshots", "/api/ops/home-snapshots/0/1"]) assert.equal((await ask(path, { "x-vega-ops-key": KEY })).status, 404, path);
  assert.match((await ask("/api/ops/home-snapshots/0", { "x-vega-ops-key": KEY })).cache, /no-store/);
});

test("HR-B3 HR-B4 a kept home is the live one byte for byte, in two statements, one on a 304", { skip }, async () => {
  await clear();
  const ask = counted(),
    scopes = await scopesNow(),
    live = [];
  assert.ok(scopes.length >= 2);
  for (const filters of scopes) live.push(await ask(pathOf(filters)));
  const unchanged = await ask(pathOf(scopes[0]), { "if-none-match": live[0].etag });
  assert.ok(live.every((r) => r.status === 200 && r.live && r.source === null && r.line.kept === undefined));
  const answers = [];
  for (const n of scopes.keys()) answers.push(await ops(ask, n));
  assert.deepEqual(keep(...answers), scopes.map(() => true));
  for (const [n, filters] of scopes.entries()) {
    const kept = await ask(pathOf(filters));
    if (!filters.archive && !filters.scope.leagueIds) {
      const { data } = JSON.parse(kept.text);
      assert.ok(data.ranks.some(([, entry]) => entry.leagueId === "l_3FJFUl"));
      assert.deepEqual(data.potwRecent.map((row) => row.minutes), [70, 90]);
    }
    assert.deepEqual([kept.text, kept.etag, kept.cache], [live[n].text, live[n].etag, live[n].cache]);
    assert.deepEqual([kept.live, kept.statements.length, kept.source, kept.line.kept], [false, 2, "kept", "kept"]);
    const again = await ask(pathOf(filters), { "if-none-match": kept.etag });
    assert.deepEqual([again.status, again.statements.length, again.etag], [304, 1, kept.etag]);
    if (n === 0) assert.equal(again.cache, unchanged.cache);
    const head = await ask(pathOf(filters), {}, "HEAD");
    assert.deepEqual([head.status, head.etag, head.live], [200, kept.etag, false]);
    const { version } = JSON.parse(kept.text).meta;
    assert.equal((await ask(`${pathOf(filters)}&v=${version}`)).live, false, "the version a page names is the kept one");
    assert.equal((await ops(ask, n)).body, undefined, "still current: only its date is given");
  }
  // Any other home, and one that names a publication: live, as before.
  assert.ok((await ask("/api/read/home?season=2025/2026&leagues=l_3FJFUl")).live);
  assert.ok((await ask(`${pathOf(scopes[0])}&generation=${JSON.parse(live[0].text).meta.generation}`)).live);
  assert.ok((await ask(`${pathOf(scopes[0])}&archive=1`)).live, "the same scope as an archive is another home");
});

test("HR-C1 HR-C2 two publications in a row: the home of now each time, whatever order the worker writes in", { skip }, async () => {
  await clear();
  let now = context.now;
  const ask = counted({ now: () => now }),
    [filters] = await scopesNow(),
    path = pathOf(filters);
  const first = await ops(ask, 0);
  keep(first);
  assert.equal((await ask(path)).source, "kept");
  await publish(filters.scope.season);
  now += 1000;
  const second = await ops(ask, 0);
  assert.notEqual(second.version, first.version);
  assert.ok(second.body);
  // The second publication, before the worker has written the first one's home.
  await publish(filters.scope.season);
  now += 1000;
  keep(second);
  const moved = await ask(path);
  assert.deepEqual([moved.status, moved.live, moved.source], [200, true, null], "a home one publication old is not served");
  const third = await ops(ask, 0);
  // The answers cross: the newest stays, by the API's clock.
  assert.deepEqual(keep(third, second, first), [true, false, false]);
  const settled = await ask(path);
  assert.deepEqual([settled.source, settled.etag, settled.text], ["kept", moved.etag, moved.text]);
  // A late « still current » of the first version touches nothing.
  keep({ ...first, body: undefined, at: new Date(now + MINUTE).toISOString() });
  assert.equal((await ask(path)).source, "kept");
});

test("HR-C3 the worker stopped: read live as before, once the home changes or two hours after its last reading", { skip }, async () => {
  await clear();
  let now = context.now;
  const ask = counted({ now: () => now }),
    [filters] = await scopesNow(),
    path = pathOf(filters);
  assert.ok((await ask(path)).live, "no home kept yet");
  keep(await ops(ask, 0));
  assert.equal((await ask(path)).source, "kept");
  now += 61 * MINUTE;
  // Still the same version, unless a kick-off came between: the worker reads the body again once an hour.
  const renewed = await ops(ask, 0);
  assert.ok(renewed.body, "an hour old: read again even unchanged");
  await asOwner((client) => client.query("UPDATE agg.home_snapshots SET version=$1", [renewed.version]));
  assert.equal((await ask(path)).source, "kept");
  now += 60 * MINUTE;
  const { version } = await ops(ask, 0);
  await asOwner((client) => client.query("UPDATE agg.home_snapshots SET version=$1", [version]));
  assert.ok((await ask(path)).live, "two hours without a reading: live");
});

test("HR-C4 another release of the read API reads its own rows only", { skip }, async () => {
  await clear();
  const ask = counted(),
    [filters] = await scopesNow();
  keep({ ...(await ops(ask, 0)), form: "0".repeat(64) });
  assert.ok((await ask(pathOf(filters))).live);
  assert.ok((await ops(ask, 0)).body, "the worker is given this release's home");
});

test("HR-C5 a live read that fails: the last home kept, found current less than 30 minutes ago, and it is said", { skip }, async () => {
  await clear();
  let now = context.now,
    down = false;
  const ask = counted({ now: () => now, fails: () => down }),
    [filters] = await scopesNow(),
    path = pathOf(filters);
  keep(await ops(ask, 0));
  const before = await ask(path);
  await publish(filters.scope.season);
  const current = await ask(path);
  assert.ok(current.live);
  down = true;
  now += 29 * MINUTE;
  const [late, said] = await muted(() => ask(path));
  assert.deepEqual([late.status, late.etag, late.source, late.line.kept, late.line.status], [200, before.etag, "late", "late", 200]);
  // Found current 29 minutes ago: no copy of it is served past the thirtieth minute, whatever fails next (C5).
  assert.equal(late.cache, "public, max-age=0, s-maxage=30, stale-while-revalidate=30, stale-if-error=30");
  // The page and its « now » are those of the kept home.
  assert.deepEqual(JSON.parse(late.text).data, JSON.parse(before.text).data);
  assert.deepEqual(said, ["read failed 57014 /api/read/home (the last home kept is served)"]);
  const [unchanged] = await muted(() => ask(path, { "if-none-match": before.etag }));
  assert.deepEqual([unchanged.status, unchanged.source, unchanged.cache], [304, "late", late.cache]);
  // Never for the version a page names, a publication, or a home that is not kept.
  const { version, generation } = JSON.parse(current.text).meta;
  for (const other of [`${path}&v=${version}`, `${path}&generation=${generation}`, "/api/read/home?season=2025/2026&leagues=l_3FJFUl"]) {
    // Half an hour on, another version may be the current one: refused as such.
    const [refused] = await muted(() => ask(other));
    assert.ok([409, 503].includes(refused.status), `${other}: ${refused.status}`);
  }
  now += 40_000;
  assert.equal((await muted(() => ask(path)))[0].cache, "public, max-age=0, s-maxage=20, stale-while-revalidate=0, stale-if-error=0", "twenty seconds left");
  now += 80_000;
  const [{ status, line }] = await muted(() => ask(path));
  assert.deepEqual([status, line.status, line.kept], [503, 503, undefined], "past half an hour, the error");
});

test("HR-C10 a live read that fails never takes the place of a newer home the distribution holds", { skip }, async () => {
  await clear();
  let now = context.now,
    down = false;
  const ask = counted({ now: () => now, fails: () => down }),
    [filters] = await scopesNow(),
    path = pathOf(filters);
  // 14:00, the home kept; 14:20, a goal: the distribution holds the home read live.
  keep(await ops(ask, 0));
  const kept = await ask(path);
  await publish(filters.scope.season);
  now += 20 * MINUTE;
  const goal = await ask(path);
  assert.ok(goal.live && goal.etag !== kept.etag);
  // 14:26, another change, and its read fails: the error, which makes the distribution serve the copy it holds (stale-if-error).
  await publish(filters.scope.season);
  now += 6 * MINUTE;
  down = true;
  for (const method of ["GET", "HEAD"]) {
    const [refused, said] = await muted(() => ask(path, { "if-none-match": goal.etag }, method));
    assert.deepEqual([refused.status, refused.source, refused.etag], method === "GET" ? [503, null, null] : [200, null, refused.etag], method);
    if (method === "GET") {
      assert.match(refused.cache, /no-store/);
      assert.equal(said.length, 1);
    }
  }
  // Nobody holds anything, or the kept home is what is held: it is served.
  assert.equal((await muted(() => ask(path)))[0].source, "late");
  assert.equal((await muted(() => ask(path, { "if-none-match": `"autre", ${kept.etag}` })))[0].status, 304);
  // Within the owner's grace too (C7).
  down = false;
  const route = createHomeReadRoute(context.reader.read, () => now, { graceMs: 30 * MINUTE }), url = new URL("https://api.test" + path);
  const graced = (tag) => route(new Request(url, tag && { headers: { "if-none-match": tag } }), url.pathname, url.searchParams);
  const settled = await ask(path);
  assert.deepEqual([(await graced()).headers.get("etag"), (await graced(settled.etag)).status, (await graced(goal.etag)).headers.get("etag")], [kept.etag, 304, settled.etag]);
});

test("HR-C6 the kept home unreadable: the live one, and never an error of its own", { skip }, async () => {
  await clear();
  const ask = counted(),
    [filters] = await scopesNow();
  const answer = await ops(ask, 0);
  keep({ ...answer, body: "{" });
  const [home, said] = await muted(() => ask(pathOf(filters)));
  assert.deepEqual([home.status, home.live, home.source], [200, true, null]);
  assert.deepEqual(said, ["kept home unreadable SyntaxError"]);
});

test("HR-C6 a parseable but incomplete home cannot displace the live one", { skip }, async () => {
  await clear();
  const ask = counted(), [filters] = await scopesNow();
  const path = pathOf(filters), live = await ask(path), answer = await ops(ask, 0);
  const { meta, data } = JSON.parse(answer.body);
  for (const body of [{}, { meta, data: {} }, { meta: {}, data }, { meta, data: { ...data, results: null } }]) {
    await clear();
    keep({ ...answer, body: JSON.stringify(body) });
    const [home] = await muted(() => ask(path));
    assert.deepEqual([home.status, home.live, home.source], [200, true, null]);
    assert.equal(home.text, live.text);
  }
});

test("HR-C7 the owner's setting: an older home within the grace, under its own version; none by default", { skip }, async () => {
  await clear();
  let now = context.now;
  const ask = counted({ now: () => now }),
    [filters] = await scopesNow(),
    path = pathOf(filters);
  keep(await ops(ask, 0));
  const before = await ask(path);
  await publish(filters.scope.season);
  now += MINUTE;
  assert.ok((await ask(path)).live, "by default, a home that changed is read live at once");
  const graced = async (more = "") => {
    const statements = [];
    const route = createHomeReadRoute((sql, ...rest) => (statements.push(sql), context.reader.read(sql, ...rest)), () => now, { graceMs: 10 * MINUTE });
    const url = new URL("https://api.test" + path + more);
    const response = await route(new Request(url), url.pathname, url.searchParams);
    return { response, live: statements.some((sql) => sql.includes(LIVE)) };
  };
  const within = await graced();
  assert.deepEqual([within.response.headers.get("etag"), within.live], [before.etag, false]);
  assert.deepEqual((await within.response.json()).data, JSON.parse(before.text).data);
  const { version } = JSON.parse((await ask(path)).text).meta;
  assert.equal((await graced(`&v=${version}`)).live, true, "the version a page names is never answered by another");
  now += 10 * MINUTE;
  assert.equal((await graced()).live, true, "past the grace, live");
});

test("HR-C9 a home past the largest answer is refused, not kept; its renewal failing keeps the one held", { skip }, async () => {
  await clear();
  const url = "https://api.test/api/ops/home-snapshots/0",
    ask = (route) => route(new Request(url, { headers: { "x-vega-ops-key": KEY } }), "/api/ops/home-snapshots/0", new URLSearchParams());
  let now = context.now;
  const route = (change) =>
    createHomeSnapshotRoute(async (sql, ...rest) => (sql.includes(LIVE) ? change(await context.reader.read(sql, ...rest)) : context.reader.read(sql, ...rest)), { key: KEY, clock: () => now });
  await assert.rejects(ask(route(([row]) => [{ ...row, source_retrieved_at: "x".repeat(1024 * 1024) }])), { status: 413 });
  const answer = await (await ask(route((rows) => rows))).json();
  assert.ok(Buffer.byteLength(answer.body) < 200_000);
  keep(answer);
  now += 61 * MINUTE;
  const { version } = await (await ask(route((rows) => rows))).json();
  await asOwner((client) => client.query("UPDATE agg.home_snapshots SET version=$1", [version]));
  const [held, said] = await muted(async () => (await ask(route(() => { throw timedOut(); }))).json());
  assert.deepEqual([held.version, held.body], [version, undefined]);
  assert.deepEqual(said, ["read failed 57014 /api/ops/home-snapshots/0"]);
});

test("HR-D4 the worker asks the read API where the site does", () => {
  const stack = readFileSync(new URL("../../../infra/aws/worker.yaml", import.meta.url), "utf8");
  assert.deepEqual(stack.match(/V2_READ_API_ORIGIN, Value: '([^']*)'/g), [`V2_READ_API_ORIGIN, Value: '${API_ORIGIN}'`]);
});

test("HR-B5 the rights: the read API reads the view alone, the calculator writes, the collection nothing", { skip }, () =>
  asOwner(async (client) => {
    const { rows } = await client.query(`SELECT r.role, has_table_privilege(r.role,'agg.home_snapshots','SELECT') AS t, has_table_privilege(r.role,'agg.home_snapshots','INSERT,UPDATE,DELETE,TRUNCATE') AS w,
      has_table_privilege(r.role,'api.home_snapshots','SELECT') AS v, has_table_privilege(r.role,'api.home_snapshots','INSERT,UPDATE,DELETE') AS vw
      FROM unnest(ARRAY['vega_read','vega_calc','vega_collect']) AS r(role)`);
    assert.deepEqual(rows, [
      { role: "vega_read", t: false, w: false, v: true, vw: false },
      { role: "vega_calc", t: true, w: true, v: rows[1].v, vw: rows[1].vw },
      { role: "vega_collect", t: rows[2].t, w: false, v: rows[2].v, vw: false },
    ]);
  }));

// The big clubs' summary, kept by the same means (docs/audits/2026-12-25/FAILURE_MODES_EUROPE_SUMMARY.md, sections B to D).
const SUMMARY = "/api/clubs/europe/summary?season=";
const composed = ({ statements }) => statements.some((sql) => sql.includes(") records"));
/** Its path for the season the site opens on, and its rank after the homes. */
async function summaryNow() {
  const homes = await scopesNow();
  return { season: homes[0].scope.season, path: SUMMARY + homes[0].scope.season, rank: homes.length };
}

test("ES-B1 the summary kept is the live one byte for byte, in two statements, one on a 304", { skip }, async () => {
  await clear();
  const ask = counted(),
    { path, rank } = await summaryNow(),
    live = await ask(path);
  assert.deepEqual([live.status, composed(live), live.statements.length, live.source, live.line.kept], [200, true, 2, null, undefined]);
  assert.ok(JSON.parse(live.text).data.clubs.length);
  const answer = await ops(ask, rank);
  assert.equal(answer.scopes, rank + 1);
  assert.deepEqual([keep(answer), (await ops(ask, rank)).body], [[true], undefined]);
  const { version, generation } = JSON.parse(live.text).meta;
  const kept = await ask(path);
  assert.deepEqual([kept.text, kept.etag, kept.cache], [live.text, live.etag, live.cache]);
  assert.deepEqual([composed(kept), kept.statements.length, kept.source, kept.line.kept], [false, 2, "kept", "kept"]);
  const again = await ask(path, { "if-none-match": live.etag });
  assert.deepEqual([again.status, again.statements.length, again.etag, again.cache], [304, 1, live.etag, live.cache]);
  const head = await ask(path, {}, "HEAD");
  assert.deepEqual([head.status, head.etag, head.statements.length], [200, live.etag, 1]);
  const named = await ask(`${path}&v=${version}`);
  assert.deepEqual([named.status, named.source, JSON.parse(named.text)], [200, "kept", JSON.parse(live.text)]);
  assert.deepEqual([(await ask(`${path}&v=${"0".repeat(16)}`)).status, (await ask(`${path}&generation=${Number(generation) + 1}`)).status], [409, 409]);
  // A read that names its publication, and another season: live, as before.
  for (const other of [`${path}&generation=${generation}`, `${SUMMARY}2024/2025`]) {
    const { status, source, ...rest } = await ask(other);
    assert.deepEqual([status, composed(rest), source], [200, true, null], other);
  }
});

test("ES-B2 nothing is read for the summary's rank without the key, and there is none after it", { skip }, async () => {
  const ask = counted(),
    { rank } = await summaryNow(),
    refused = await ask(`/api/ops/home-snapshots/${rank}`);
  assert.deepEqual([refused.status, refused.statements.length], [401, 0]);
  assert.equal((await ask(`/api/ops/home-snapshots/${rank + 1}`, { "x-vega-ops-key": KEY })).status, 404);
});

test("ES-C1 a publication: the summary of now at once, read live, and kept again two hours after the last reading", { skip }, async () => {
  await clear();
  let now = context.now;
  const ask = counted({ now: () => now }),
    { season, path, rank } = await summaryNow();
  const first = await ops(ask, rank);
  keep(first);
  const before = await ask(path);
  await publish(season);
  now += 5 * MINUTE;
  const moved = await ask(path);
  assert.deepEqual([moved.status, composed(moved), moved.source], [200, true, null]);
  assert.notEqual(moved.etag, before.etag);
  // The worker asks five minutes later: nothing is composed, and what it writes of the answer changes nothing.
  const early = await ask(`/api/ops/home-snapshots/${rank}`, { "x-vega-ops-key": KEY });
  assert.equal(composed(early), false);
  const { body, version } = JSON.parse(early.text);
  assert.deepEqual([body, version === first.version], [undefined, false]);
  assert.deepEqual(keep(JSON.parse(early.text)), [false]);
  assert.equal((await ask(path)).source, null);
  now = context.now + 119 * MINUTE;
  assert.equal((await ops(ask, rank)).body, undefined);
  now += MINUTE;
  const live = await ask(path);
  const second = await ops(ask, rank);
  assert.ok(second.body);
  // Two workers cross (a Deploy): the newest stays, by the API's clock.
  assert.deepEqual(keep(second, first), [true, false]);
  const settled = await ask(path);
  assert.deepEqual([settled.source, settled.etag, settled.text], ["kept", live.etag, live.text]);
});

test("ES-C2 no row, another release's row, or yesterday's: read live", { skip }, async () => {
  await clear();
  let now = context.now;
  const ask = counted({ now: () => now }),
    { path, rank } = await summaryNow(),
    answer = await ops(ask, rank);
  assert.ok(composed(await ask(path)), "the worker off: nothing kept");
  keep({ ...answer, form: "0".repeat(64) });
  assert.ok(composed(await ask(path)), "a form this release did not write");
  assert.ok((await ops(ask, rank)).body, "the worker is given this release's summary");
  keep(answer);
  assert.equal((await ask(path)).source, "kept");
  now += 24 * 60 * MINUTE;
  assert.ok(composed(await ask(path)), "the day is in the version: the worker stopped, it serves a day at most");
});

test("ES-C3 the summary kept unreadable, or replaced between the two statements: the live one, never an error of its own", { skip }, async () => {
  await clear();
  const ask = counted(),
    { path, rank } = await summaryNow(),
    live = await ask(path),
    answer = await ops(ask, rank);
  keep({ ...answer, body: "{" });
  const [broken, said] = await muted(() => ask(path));
  assert.deepEqual([broken.text, composed(broken), broken.source], [live.text, true, null]);
  assert.deepEqual(said, ["kept summary unreadable SyntaxError"]);
  await clear();
  keep(answer);
  const handle = createHandler({
    clock: () => context.now, mediaBase: "https://media.test/",
    read: async (sql, ...rest) => {
      if (sql.startsWith("SELECT h.version,h.body")) await asOwner((client) => client.query("UPDATE agg.home_snapshots SET version=$1", ["0".repeat(16)]));
      return context.reader.read(sql, ...rest);
    },
  });
  const crossed = await handle(new Request("https://api.test" + path));
  assert.deepEqual([crossed.headers.get("x-vega-home"), crossed.headers.get("etag"), await crossed.text()], [null, live.etag, live.text]);
});

test("ES-C3 a parseable summary still needs the requested season, matching publication and complete collections", { skip }, async () => {
  await clear();
  const ask = counted(), { path, rank } = await summaryNow();
  const live = await ask(path), answer = await ops(ask, rank);
  const { meta, data } = JSON.parse(answer.body);
  for (const broken of [
    { season: "2000/2001" }, { generation: String(Number(meta.generation) + 1) },
    { clubs: null }, { women: {} }, { levels: [] }, { uefa: null }, { leagues: false },
    { clubs: [{ ...data.clubs[0], european: {} }] },
    { leagues: [null] }, { leagues: [] }, { uefa: [null] }, { women: [null] },
    { clubs: [{ ...data.clubs[0], id: null }] },
    ...[null, undefined, "", 42].map((name) => ({ clubs: [{ ...data.clubs[0], name }] })),
    { clubs: [{ ...data.clubs[0], leagueId: "unknown" }] },
    { clubs: [{ ...data.clubs[0], domestic: { played: -1 } }] },
    ...[{ matchIds: [] }, { ...data.clubs[0].european, played: -1 },
      { ...data.clubs[0].european, played: 1, matchIds: [] },
      { ...data.clubs[0].european, values: null }, { ...data.clubs[0].european, coverage: [] }]
      .map((european) => ({ clubs: [{ ...data.clubs[0], european }] })),
  ]) {
    await clear();
    keep({ ...answer, body: JSON.stringify({ meta, data: { ...data, ...broken } }) });
    const [summary] = await muted(() => ask(path));
    assert.deepEqual([summary.status, composed(summary), summary.source], [200, true, null]);
    assert.equal(summary.text, live.text);
  }
});

test("ES-C5 changing a competition's public key inside the same pool invalidates its saved summary", { skip }, async () => {
  await clear();
  const ask = counted(), { path, rank } = await summaryNow();
  const old = await ask(path), { data } = JSON.parse(old.text);
  const former = data.clubs[0].leagueId, other = data.leagues.find((l) => l.id !== former).id;
  assert.deepEqual(keep(await ops(ask, rank)), [true]);
  await asOwner(async (db) => {
    const change = (a, b) => db.query("UPDATE core.provider_ids SET provider_key=$2 WHERE entity_type='competition' AND provider='pitchapi' AND provider_key=$1", [a, b]);
    assert.equal((await change(former, other)).rowCount, 1);
    try {
      const current = await ask(path, { "if-none-match": old.etag });
      assert.equal(current.status, 200);
      assert.ok(JSON.parse(current.text).data.clubs.some((club) => club.leagueId === other));
      assert.notEqual(current.etag, old.etag);
    } finally {
      await change(other, former);
      await clear();
    }
  });
});

for (const mode of ["pinned", "live", "worker"]) {
  test(`ES-C5 the ${mode} summary takes its version from the same statement as a changed club name`, { skip }, async () => {
    await clear();
    const ask = counted(), { path, rank } = await summaryNow();
    const old = await ask(path), { meta, data } = JSON.parse(old.text);
    await asOwner(async (db) => {
      const { rows: [club] } = await db.query("SELECT team_id,name FROM api.team_keys WHERE public_id=$1", [data.clubs[0].id]);
      let changed = false;
      const crossed = counted({ beforeRead: async (sql) => {
        if (!sql.includes(") records")) return;
        await db.query("UPDATE core.teams SET name=$1 WHERE id=$2", [club.name + " II", club.team_id]);
        changed = true;
      } });
      try {
        const answer = mode === "worker" ? await ops(crossed, rank)
          : await crossed(mode === "pinned" ? path + "&v=" + meta.version : path);
        assert.ok(changed);
        const fresh = await ask(path);
        assert.notEqual(fresh.etag, old.etag);
        assert.ok(JSON.parse(fresh.text).data.clubs.some((c) => c.name === club.name + " II"));
        if (mode === "pinned") assert.equal(answer.status, 409);
        if (mode === "live") {
          assert.equal(answer.etag, fresh.etag);
          assert.equal(answer.text, fresh.text);
          assert.equal(answer.statements.length, 2);
        }
        if (mode === "worker") {
          assert.equal(answer.version, JSON.parse(fresh.text).meta.version);
          assert.deepEqual(keep(answer), [true]);
          assert.equal((await ask(path)).source, "kept");
        }
      } finally {
        await db.query("UPDATE core.teams SET name=$1 WHERE id=$2", [club.name, club.team_id]);
        await clear();
      }
    });
  });
}

test("ES-C4 a summary past the largest row is refused, not kept, and served live as before", { skip }, async () => {
  await clear();
  const { path, rank } = await summaryNow(),
    big = async (sql, ...rest) => {
      const rows = await context.reader.read(sql, ...rest);
      return sql.includes(") records") ? [{ ...rows[0], women: ["x".repeat(1024 * 1024)] }] : rows;
    };
  const handle = createHandler({ read: big, clock: () => context.now, opsKey: KEY, mediaBase: "https://media.test/" });
  assert.equal((await handle(new Request(`https://api.test/api/ops/home-snapshots/${rank}`, { headers: { "x-vega-ops-key": KEY } }))).status, 413);
  assert.equal((await handle(new Request("https://api.test" + path))).status, 200);
});

// The seasons before, kept in turn at the same rank (docs/audits/2026-12-27/FAILURE_MODES_EUROPE.md).
test("EU-A1 the seasons before the one the site opens on, the latest first", () => {
  const seasons = ["2027/2028", "2026/2027", "2024/2025", "2025/2026", "2025"].map((id) => ({ id, chunks: [] }));
  assert.deepEqual(pastSeasons({ defaultSeason: "2026/2027", seasons }), ["2025/2026", "2024/2025"]);
  assert.deepEqual([pastSeasons({ defaultSeason: null, seasons }), pastSeasons({ defaultSeason: "2024/2025", seasons })], [[], []]);
});

/** Two seasons before the one of the test base, a Ligue 1 match each; then the rank they share, and one round of the worker. */
async function pastNow(ask) {
  const script = `
import sys
sys.path[:0] = [sys.argv[1]]
from vega.store import connect_local, Store
db = connect_local(sys.argv[2])
x = db.execute
with db.transaction():
    for season in (2023, 2024):
        Store(db).season(f"{season}/{season + 1}")
        if x("INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label) VALUES (%s,1,%s,%s) ON CONFLICT DO NOTHING", (9000 + season, season, f"{season}/{season + 1}")).rowcount:
            x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date,kickoff_at)
                 VALUES (%s,%s,%s,'pitchapi','finished',1,2,2,1,%s,%s)""", (9000 + season, 9000 + season, season, f"{season}-09-01", f"{season}-09-01T19:00:00Z"))
            x("INSERT INTO core.match_coverage(season_id,match_id,team_stats) VALUES (%s,%s,'ok')", (season, 9000 + season))
            for team in (1, 2):
                x("INSERT INTO core.team_match_stats(season_id,match_id,team_id,period,xg,total_shots) VALUES (%s,%s,%s,'all',%s,9)", (season, 9000 + season, team, team + 0.25))
    x("SELECT ops.refresh_editions()")
    x("DELETE FROM ops.dirty_editions")
`;
  const done = spawnSync("python3", ["-c", script, BACKEND, process.env.VEGA_V2_API_NODE_TEST_DSN], { encoding: "utf8" });
  assert.equal(done.status, 0, done.stderr);
  const { rank } = await summaryNow(),
    seasons = pastSeasons((await get("/api/dashboard/manifest")).body);
  assert.deepEqual(seasons, ["2024/2025", "2023/2024"]);
  const round = async () => {
    const answer = await ops(ask, rank);
    return [seasons.find((season) => summaryKey(season) === answer.key) ?? "now", Boolean(answer.body), keep(answer)[0]];
  };
  return { seasons, rank, round };
}

test("EU-A2 the season in progress first, then each season before it, one a round: the live answer byte for byte", { skip }, async () => {
  await clear();
  let now = context.now;
  const ask = counted({ now: () => now }),
    { seasons, round } = await pastNow(ask),
    live = new Map();
  for (const season of seasons) live.set(season, await ask(SUMMARY + season));
  assert.ok([...live.values()].every(({ text }) => JSON.parse(text).data.clubs.some((club) => club.european.played)));
  assert.deepEqual(await round(), ["now", true, true]);
  const written = [];
  for (let i = 0; i < seasons.length; i++) {
    now += 5 * MINUTE;
    written.push(await round());
  }
  assert.deepEqual(written.map(([season]) => season).sort(), [...seasons].sort());
  assert.ok(written.every(([, body, kept]) => body && kept));
  // All held: nothing is composed, and the answer is the season in progress again.
  now += 5 * MINUTE;
  assert.deepEqual(await round(), ["now", false, false]);
  for (const season of seasons) {
    const kept = await ask(SUMMARY + season),
      then = live.get(season);
    assert.deepEqual([kept.text, kept.etag, kept.cache], [then.text, then.etag, then.cache]);
    assert.deepEqual([composed(then), then.source, composed(kept), kept.source, kept.statements.length], [true, null, false, "kept", 2]);
  }
});

test("EU-B1 a past season corrected: read live at once, kept again two hours after its last reading, the season in progress undisturbed", { skip }, async () => {
  await clear();
  let now = context.now;
  const ask = counted({ now: () => now }),
    { seasons, round } = await pastNow(ask),
    [season] = seasons;
  /** The seasons read in as many rounds as each needs to have its turn, the first one `minutes` after the test's start. */
  const from = async (minutes) => {
    const read = [];
    for (const i of [0, ...seasons].keys()) {
      now = context.now + (minutes + 5 * i) * MINUTE;
      const [name, body] = await round();
      if (body) read.push(name);
    }
    return read;
  };
  assert.deepEqual((await from(0)).sort(), [...seasons, "now"].sort());
  assert.equal((await ask(SUMMARY + season)).source, "kept");
  await publish(season);
  const moved = await ask(SUMMARY + season);
  assert.deepEqual([moved.status, moved.source, composed(moved)], [200, null, true]);
  assert.deepEqual(await from(105), [], "not before two hours");
  assert.equal((await ask(SUMMARY + season)).source, null);
  assert.deepEqual(await from(130), [season]);
  const again = await ask(SUMMARY + season);
  assert.deepEqual([again.source, again.etag, again.text], ["kept", moved.etag, moved.text]);
  for (const other of [seasons[1], (await summaryNow()).season]) assert.equal((await ask(SUMMARY + other)).source, "kept");
});

test("EU-B2 a past season that fails to be read, or is too large, is said once and stops nobody", { skip }, async () => {
  await clear();
  const now = context.now,
    { rank } = await pastNow(counted());
  keep(await ops(counted(), rank));
  for (const [spoil, code] of [
    [() => { throw timedOut(); }, "57014"],
    [(rows) => [{ ...rows[0], women: ["x".repeat(1024 * 1024)] }], "Error"],
  ]) {
    const handle = createHandler({
      read: async (sql, ...rest) => {
        const rows = await context.reader.read(sql, ...rest);
        return sql.includes(") records") ? spoil(rows) : rows;
      },
      clock: () => now, opsKey: KEY, mediaBase: "https://media.test/",
    });
    const [response, said] = await muted(() => handle(new Request(`https://api.test/api/ops/home-snapshots/${rank}`, { headers: { "x-vega-ops-key": KEY } })));
    const answer = await response.json();
    assert.deepEqual([response.status, answer.key, answer.body], [200, summaryKey((await summaryNow()).season), undefined]);
    assert.equal(said.length, 1);
    assert.match(said[0], new RegExp(`^read failed ${code} /api/ops/home-snapshots/${rank} \\d{4}/\\d{4}$`));
  }
});

test("club key changes expire every affected past comparison without recooking other seasons", { skip }, async () => {
  await clear();
  let now = context.now;
  const ask = counted({ now: () => now });
  const { seasons, rank } = await pastNow(ask);
  const current = (await summaryNow()).path;
  const seasonKeys = seasons.map((s) => Number(s.slice(0, 4)));
  const clubKey = (row) => JSON.parse(row.text).data.clubs.find((c) => c.name === "Test Highbridge")?.id;
  await asOwner(async (db) => {
    await db.query("INSERT INTO core.teams(id, name, country_code) VALUES (74001,'Test Highbridge','FRA'), (74002,'Another club','FRA')");
    await db.query("UPDATE core.matches SET home_team_id=74001 WHERE season_id=ANY($1) AND id=9000+season_id", [seasonKeys]);
    try {
      const delayed = [];
      for (let i = 0; i <= seasons.length; i++) {
        const answer = await ops(ask, rank);
        assert.deepEqual(keep(answer), [true]);
        delayed.push(answer);
        now += 5 * MINUTE;
      }
      const paths = seasons.map((s) => SUMMARY + s);
      const old = await Promise.all(paths.map((path) => ask(path)));
      for (const row of old) assert.deepEqual([row.source, clubKey(row)], ["kept", "t_v0074001"]);
      const previous = await ask(current);
      assert.equal(previous.source, "kept");

      let held = old;
      for (const [command, key] of [
        ["INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES('team','pitchapi','t_TEST01',74001)", "t_TEST01"],
        ["UPDATE core.provider_ids SET entity_id=74002 WHERE provider_key='t_TEST01'", "t_v0074001"],
        ["UPDATE core.provider_ids SET entity_id=74001 WHERE provider_key='t_TEST01'", "t_TEST01"],
        ["UPDATE core.provider_ids SET is_current=false WHERE provider_key='t_TEST01'", "t_v0074001"],
        ["UPDATE core.provider_ids SET is_current=true WHERE provider_key='t_TEST01'", "t_TEST01"],
        ["DELETE FROM core.provider_ids WHERE provider_key='t_TEST01'", "t_v0074001"],
      ]) {
        await db.query(command);
        const fresh = [];
        for (const [i, path] of paths.entries()) {
          const next = await ask(path, { "if-none-match": held[i].etag });
          assert.equal(next.status, 200, command);
          assert.equal(clubKey(next), key, command);
          assert.equal(clubKey(await ask(path)), key);
          assert.equal((await ask(path, { "if-none-match": next.etag })).status, 304);
          fresh.push(next);
        }
        assert.equal((await ask(current, { "if-none-match": previous.etag })).status, 304);
        assert.equal((await ask(current)).source, "kept");
        held = fresh;
        // A delayed answer cannot make a former identity current again.
        if (key === "t_TEST01") {
          keep(...delayed);
          for (const path of paths) assert.equal(clubKey(await ask(path)), key);
        }
      }
      const match = 9000 + seasonKeys[0];
      const firstClub = (row) => JSON.parse(row.text).data.clubs.find((c) => c.name === "Test Highbridge");
      const matchIds = (row) => firstClub(row).european.matchIds;
      assert.deepEqual(matchIds(held[0]), ["m_v" + String(match).padStart(7, "0")]);
      await db.query("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES('match','pitchapi','m_TEST01',$1)", [match]);
      const changed = await ask(paths[0], { "if-none-match": held[0].etag });
      assert.equal(changed.status, 200);
      assert.deepEqual(matchIds(changed), ["m_TEST01"]);
      assert.equal((await ask(paths[1], { "if-none-match": held[1].etag })).status, 304);
      await db.query("UPDATE core.provider_ids SET is_current=false WHERE provider_key='m_TEST01'");
      const reverted = await ask(paths[0], { "if-none-match": changed.etag });
      assert.equal(reverted.status, 200);
      assert.deepEqual(matchIds(reverted), matchIds(held[0]));
      await db.query("BEGIN");
      try {
        // A whole edition, beside several thousand out-of-scope games.
        await db.query(`INSERT INTO core.matches(id, competition_season_id, season_id, source, status, home_team_id, away_team_id,
                        home_score, away_score, match_date)
          SELECT 910000+n,9000+sid,sid,'pitchapi','finished',74001,2,1,0,make_date(sid,9,1)
          FROM generate_series(1,30000) n
          CROSS JOIN LATERAL (SELECT CASE WHEN n<=3000 THEN $1::integer ELSE $2::integer END sid) s`, seasonKeys.slice(0, 2));
        await db.query("ANALYZE core.matches");
        await db.query(`INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
          SELECT 'match','pitchapi','m_'||n::text,n
          FROM generate_series(910001,940000) n`);
        await db.query("ANALYZE core.provider_ids");
        await db.query("SET LOCAL ROLE vega_read");
        await db.query("SET LOCAL work_mem='4MB'");
        const plans = [];
        await summaryVersion(async (sql, args) => {
          const { rows } = await db.query("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, args);
          plans.push(rows[0]["QUERY PLAN"][0]);
          return (await db.query(sql, args)).rows;
        }, seasons[0], now);
        assert.equal(plans.length, 1);
        const [{ Plan: plan, "Execution Time": ms }] = plans;
        assert.equal(plan["Temp Written Blocks"], 0);
        const walk = (n) => [n, ...(n.Plans || []).flatMap(walk)];
        const nodes = walk(plan);
        const chosen = nodes.find((n) => n["Subplan Name"] === "CTE fixtures");
        assert.equal(chosen?.["Actual Rows"], 3001);
        assert.equal(chosen["Actual Loops"], 1);
        for (const n of nodes.filter((n) => ["matches", "provider_ids"].includes(n["Relation Name"]))) {
          assert.ok(n["Actual Loops"] * (n["Actual Rows"] + (n["Rows Removed by Filter"] || 0)) < 10000,
            n["Node Type"] + " on " + n["Relation Name"] + " across other seasons");
        }
        assert.ok(!nodes.some((n) => /^(shots|match_actions|player_match_stats)/.test(n["Relation Name"])));
        console.info("European comparison validator", { ms, blocks: plan["Shared Hit Blocks"], temp: plan["Temp Written Blocks"] });
      } finally {
        await db.query("ROLLBACK");
      }
    } finally {
      await db.query("DELETE FROM core.provider_ids WHERE provider_key IN ('t_TEST01','m_TEST01')");
      await db.query("UPDATE core.matches SET home_team_id=1 WHERE home_team_id=74001");
      await db.query("DELETE FROM core.teams WHERE id IN (74001,74002)");
    }
  });
});
