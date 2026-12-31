// The points a league takes from a club are on its official table alone: the API's home counts what the matches gave.
//  HP-1 the title race says 27 where the table says 26: the figure, the end of the curve, the order and the gaps read
//       aloud follow the table; what the club had before its last match stays.
//  HP-2 a league that took nothing keeps the API's own rows, and its order between level clubs.
//  HP-3 a page drawn with 27, corrected under the reader's eyes: the server brings the points taken with the page.
//  HP-4 a table that fails or is late neither holds the page nor makes it old: the browser reads that league itself.
//  HP-5 a winning streak's points are those of the same table.
//  HP-6 from a match's end to the official table's next read the API gives its own, which says nothing of the points
//       taken: they came back for an hour. The last official one kept says them.
//  HP-7 the cards' own reads take all the page's time: the tables take none of what is left to end it with.
//  HP-8 the schedule wrote 27 for an instant, then 26: a block is told that the table has not answered yet, and only then.
import test from "node:test";
import assert from "node:assert/strict";
import { React, compile, defaultI18nContext, renderToStaticMarkup, src } from "./support/render-component.mjs";
import { prepareHomeBootstrap } from "../dashboard/frontend/src/server/home-bootstrap.js";
import { ResourceBootstrapContext } from "../dashboard/frontend/src/services/resource-bootstrap.js";

const LEAGUE = "l_3FJFUl", SEASON = "2026/2027";
const h = React.createElement, { t } = defaultI18nContext;
const club = (id, ...cumulative) => ({ id, name: id, points: cumulative.at(-1), cumulative, form: ["W"] });
const FIRST = club("t_first1", 1, 2, 2, 5, 8, 11, 14, 17, 20, 23, 26, 29, 32, 35);
const DOCKED = club("t_docked", 3, 3, 3, 3, 3, 6, 9, 12, 15, 18, 18, 21, 24, 27);
const THIRD = club("t_third1", 1, 4, 7, 8, 11, 11, 14, 14, 17, 20, 23, 23, 24, 24);
const LEVEL = club("t_level1", 3, 4, 7, 8, 11, 11, 14, 14, 17, 17, 20, 20, 23, 24);
const ROWS = [FIRST, DOCKED, THIRD, LEVEL];

const stubs = {
  "next/link": { __esModule: true, default: ({ children, href, prefetch, ...rest }) => h("a", { href, ...rest }, children) },
  "./Icon.jsx": { __esModule: true, default: () => null },
  "./UI.jsx": { Media: () => null, Segments: () => null },
  "../hooks/FootballContext.jsx": { useFootballData: () => ({ season: SEASON, manifest: {}, href: (path, query) => `${path}?${new URLSearchParams(query)}` }) },
  "../services/home-insights.js": await src("services/home-insights.js"),
  "../services/format.js": await src("services/format.js"),
  "../services/player-leaderboard.js": { playerLeaderboardHref: () => "#" },
  "../services/points-deducted.js": await src("services/points-deducted.js"),
  "./HomeCommon.jsx": { ChartTip: () => null, Kicker: ({ children }) => children, FormDots: () => null, clubLabel: (name) => name, ordinal: (n) => `${n}e`, relativeDay: () => "Demain", fixtureHref: () => "#" },
  "./HomeGrade.jsx": { countLabel: String },
  // Absent before the fix: the blocks then write what the API sends.
  "../hooks/usePointsTaken.js": await src("hooks/usePointsTaken.js").catch(() => ({})),
};
/** A block of the home as the server draws it, with the points each league took. */
const draw = (component, props, taken) =>
  renderToStaticMarkup(h(ResourceBootstrapContext.Provider, { value: { resources: {}, pointsTaken: { [SEASON]: { [LEAGUE]: taken } } } }, h(component, props)));

/** What the race writes and draws, club by club: points, gap read aloud, the heights of its curve and of its dot. */
async function race(taken, rows = ROWS) {
  const { default: TitleRace } = await compile("components/HomeTitleRace.jsx", stubs);
  const markup = draw(TitleRace, { tables: [{ leagueId: LEAGUE, played: 14, rows }], competitions: new Map(), initial: LEAGUE }, taken);
  const curves = [...markup.matchAll(/<path d="([^"]+)"[^>]*><\/path><circle[^>]*cy="([\d.-]+)"/g)];
  const written = [...markup.matchAll(/title="(t_\w+)">t_\w+<span class="sr-only">([^<]*)<[\s\S]*?<b>(-?\d+)<\/b>/g)];
  assert.equal(written.length, rows.length);
  return written.map(([, id, gap, points], i) => ({
    id,
    gap,
    points: Number(points),
    curve: curves[i][1].split(/[ML]/).filter(Boolean).map((at) => Number(at.split(",")[1])),
    dot: Number(Number(curves[i][2]).toFixed(1)),
  }));
}
const behind = (diff) => t("home.pointsBehind", { diff });

test("HP-1: a point taken leaves the race's figure, the end of its curve, its order and its gaps", async () => {
  const [first, docked, third] = await race({ t_docked: 1 });
  assert.deepEqual([first.points, docked.points, third.points], [35, 26, 24]);
  assert.deepEqual([docked.gap, third.gap], [behind(9), behind(11)]);
  // On one scale: 26 is two elevenths of the way from 24 to 35. The dot closes the curve.
  assert.ok(Math.abs((third.dot - docked.dot) / (third.dot - first.dot) - 2 / 11) < 0.01, `${third.dot} ${docked.dot} ${first.dot}`);
  assert.equal(docked.curve.at(-1), docked.dot);
  const raw = await race({});
  assert.deepEqual(docked.curve.slice(0, -1), raw[1].curve.slice(0, -1));

  // Four points: the third passes, and the gaps are those of the new order.
  assert.deepEqual((await race({ t_docked: 4 })).map(({ id, points, gap }) => [id, points, gap]), [
    ["t_first1", 35, t("home.pointsAhead", { diff: 11 })],
    ["t_third1", 24, behind(11)],
    ["t_level1", 24, behind(11)],
    ["t_docked", 23, behind(12)],
  ]);
  // Nine from the leader: another leads.
  const led = await race({ t_first1: 9 });
  assert.deepEqual([led[0].id, led[0].gap, led[1].points], ["t_docked", t("home.pointsAhead", { diff: 1 }), 26]);
  // What it had before its last match is higher than any club now: the curve stays in its frame.
  assert.ok(Math.min(...led.flatMap(({ curve }) => curve)) > 0);
});

test("HP-2: a league that took nothing keeps the API's rows and their order", async () => {
  assert.deepEqual((await race({})).map(({ id, points }) => [id, points]), ROWS.map(({ id, points }) => [id, points]));
});

const now = Date.parse("2026-12-30T12:00:00Z");
const LEAGUES = [LEAGUE, "l_4WFCIZ", "l_0ALvwF", "l_999999"];
const row = (id, wins, draws, losses, points) => ({ id, wins, draws, losses, played: wins + draws + losses, points });
const TABLES = {
  [LEAGUE]: { source: "SportScore", tables: [{ rows: [row("t_first1", 11, 2, 1, 35), row("t_docked", 9, 0, 5, 26), row("t_third1", 7, 3, 4, 24)] }] },
  l_4WFCIZ: { source: "SportScore", tables: [{ rows: [row("t_other1", 11, 5, 1, 38)] }] },
};
/** The home as the server prepares it. `standings(league)` answers, throws or hangs; `kept`: the last answer kept, by
 * league; `cards`: how long the cards' own read takes; `timeoutMs`: the page's time. */
async function home(standings, { kept = {}, cards = 0, timeoutMs, featured, tableTiming, manifestAt } = {}) {
  const asked = [];
  const read = async (path, { onHeaders, onKept } = {}) => {
    const url = new URL(path, "https://api.test");
    if (url.pathname === "/api/dashboard/manifest") {
      if (manifestAt) onKept(manifestAt);
      return { storage: "aws-relational", publicationVersion: "42", defaultSeason: SEASON, capabilities: { compactReads: { home: true } }, competitions: LEAGUES.map((id) => ({ id, name: id, country: "FRA" })), seasons: [{ id: SEASON, chunks: [] }] };
    }
    if (url.pathname !== "/api/standings") {
      if (cards) await new Promise((resolve) => setTimeout(resolve, cards));
      return { data: { featured, tables: LEAGUES.map((leagueId) => ({ leagueId, rows: ROWS })) }, meta: { generation: "42" } };
    }
    if (tableTiming) onHeaders?.(new Headers(tableTiming.headers), tableTiming.at);
    asked.push([url.searchParams.get("competition"), url.searchParams.get("season")]);
    return standings(url.searchParams.get("competition"));
  };
  read.kept = async (path) => {
    const body = path.startsWith("/api/standings?") && kept[new URL(path, "https://api.test").searchParams.get("competition")];
    return body ? { body, at: Date.now() - 3600_000 } : undefined;
  };
  const bootstrap = await prepareHomeBootstrap(
    new URLSearchParams(),
    { preferences: { focus: "all", onboardingComplete: true, favoriteLeagueIds: LEAGUES } },
    read,
    now,
    { timeoutMs },
  );
  return { bootstrap, asked };
}

test("HP-3: the points taken come with the page, none for a league without an official table, which is not asked", async () => {
  const { bootstrap, asked } = await home(async (league) => TABLES[league] ?? null);
  assert.deepEqual(bootstrap.pointsTaken, { [SEASON]: { [LEAGUE]: { t_docked: 1 }, l_4WFCIZ: {}, l_0ALvwF: {}, l_999999: {} } });
  assert.deepEqual(asked.sort(), [["l_0ALvwF", SEASON], [LEAGUE, SEASON], ["l_4WFCIZ", SEASON]]);
});

test("HP-4: a table that fails or is late neither holds the page nor makes it old", async () => {
  const from = Date.now();
  const { bootstrap } = await home((league) => (league === LEAGUE ? TABLES[league] : league === "l_4WFCIZ" ? Promise.reject(new Error("503")) : new Promise(() => {})));
  assert.ok(Date.now() - from < 900, `${Date.now() - from} ms`);
  assert.equal(bootstrap.homeReady, true);
  assert.equal(bootstrap.createdAt, now);
  assert.deepEqual(bootstrap.pointsTaken, { [SEASON]: { [LEAGUE]: { t_docked: 1 }, l_999999: {} } });
});

test("HP-5: a winning streak's points are the official ones", async () => {
  const { default: SeasonTables } = await compile("components/HomeSeasonTables.jsx", { ...stubs, "../i18n/formatters.js": { formatClock: () => "20:00", useVisitorTimeZone: () => "Europe/Paris" } });
  const streak = { id: "t_docked", name: "t_docked", leagueId: LEAGUE, streak: 7, rank: 2, points: 27, played: 14 };
  const said = (taken) => draw(SeasonTables, { streak, defences: [], competitions: new Map(), now }, taken);
  const line = (points) => t("home.streakLead", { rank: "2e", comp: "", points, played: 14 });
  assert.ok(said({ t_docked: 1 }).includes(line(26)));
  assert.ok(said({}).includes(line(27)));
});

test("HP-6: the API's own table does not say what was taken: the last official one kept does, else the browser asks", async () => {
  const own = (league) => ({ source: "Vega", tables: [{ rows: TABLES[league].tables[0].rows.map((r) => ({ ...r, points: 3 * r.wins + r.draws })) }] });
  const answers = async (league) => (TABLES[league] ? own(league) : null);
  const taken = async (options) => (await home(answers, options)).bootstrap.pointsTaken[SEASON];
  assert.deepEqual(await taken({ kept: TABLES }), { [LEAGUE]: { t_docked: 1 }, l_4WFCIZ: {}, l_0ALvwF: {}, l_999999: {} });
  assert.deepEqual(await taken(), { l_0ALvwF: {}, l_999999: {} });
  assert.deepEqual((await home(async (league) => TABLES[league] ?? null, { kept: { [LEAGUE]: own(LEAGUE) } })).bootstrap.pointsTaken[SEASON][LEAGUE], { t_docked: 1 });
});

test("HP-7: a slow page keeps the time it ends with: the tables take what is kept, and wait for no answer", async () => {
  const from = Date.now();
  const { bootstrap } = await home(() => new Promise(() => {}), { kept: TABLES, cards: 480, timeoutMs: 500 });
  assert.ok(Date.now() - from < 700, `${Date.now() - from} ms`);
  assert.deepEqual(bootstrap.pointsTaken, { [SEASON]: { [LEAGUE]: { t_docked: 1 }, l_4WFCIZ: {}, l_999999: {} } });
});

test("HP-8: a block tells a table that has not answered from a league that took nothing", () => {
  const { usePointsTaken } = stubs["../hooks/usePointsTaken.js"];
  const told = (league, brought) => {
    let taken = "not drawn";
    const Block = () => ((taken = usePointsTaken(league, SEASON)), null);
    renderToStaticMarkup(h(ResourceBootstrapContext.Provider, { value: { resources: {}, pointsTaken: brought && { [SEASON]: { [LEAGUE]: brought } } } }, h(Block)));
    return taken && Object.fromEntries(taken);
  };
  assert.equal(told(LEAGUE), undefined);
  assert.deepEqual(told(LEAGUE, { t_docked: 1 }), { t_docked: 1 });
  assert.deepEqual(told(LEAGUE, {}), {});
  // No league, or a cup: nothing to wait for.
  assert.deepEqual(told(null), {});
});

// A production week cannot expose a missing, stale, or split official table on
// demand. Drive the entire server-side preparation with those API responses.
// A late answer must remain available for deductions without seeding old ranks.
// An unrelated season, one missing team, playoff group or partial table must
// never displace the official regular-season positions or suppress a retry.
test("the featured clubs' official positions share the points read and respect its freshness", async () => {
  const featured = { leagueId: LEAGUE, season: SEASON, home: FIRST, away: DOCKED };
  const path = "/api/standings?" + new URLSearchParams({ competition: LEAGUE, season: SEASON });
  const key = "home-competition-table:" + path;
  const rows = TABLES[LEAGUE].tables[0].rows.map((entry, i) => ({ ...entry, position: i + 1 }));
  const partial = { incomplete: true, rows: [rows[1], rows[0]] };
  const table = { source: "SportScore", season: SEASON, tables: [{ stage: "regular", rows }] };
  const serve = (body, match = featured, kept = {}) =>
    home(async (id) => id === LEAGUE ? body : null, { featured: match, kept });
  const { bootstrap, asked } = await serve(table);
  assert.equal(asked.filter(([id]) => id === LEAGUE).length, 1);
  assert.deepEqual(bootstrap.pointsTaken[SEASON][LEAGUE], { [DOCKED.id]: 1 });
  assert.deepEqual(bootstrap.resources[key]?.tables, [
    { stage: "regular", rows: rows.map(({ id, position }) => ({ id, position })) },
  ]);
  assert.ok(bootstrap.resourceUntil[key] <= bootstrap.createdAt + 60_000);
  const split = await serve({ ...table, tables: [partial, ...table.tables] });
  assert.deepEqual(split.bootstrap.resources[key], bootstrap.resources[key]);
  for (const bad of [
    { ...table, source: "Vega" },
    { ...table, tables: [partial] },
    { ...table, season: "other" },
    { ...table, tables: [{ rows: rows.slice(1) }] },
    { ...table, tables: [{ rows: [{ id: FIRST.id, position: null }, rows[1]] }] },
    null,
  ]) assert.equal((await serve(bad)).bootstrap.resources[key], undefined);
  const old = await serve(null, featured, { [LEAGUE]: table });
  assert.equal(old.bootstrap.resources[key], undefined);
  const unrelated = await serve(table, { ...featured, season: "other" });
  assert.ok(!Object.keys(unrelated.bootstrap.resources).some((k) => k.startsWith("home-competition-table:")));
});

// An end-to-end page cannot force the host to reuse a 59-second-old response.
// Exercise server preparation with the reader's real Date/Age metadata contract.
test("an older position keeps its original minute without ageing the home", async () => {
  const featured = { leagueId: LEAGUE, season: SEASON, home: FIRST, away: DOCKED };
  const key = "home-competition-table:/api/standings?" + new URLSearchParams({ competition: LEAGUE, season: SEASON });
  const rows = TABLES[LEAGUE].tables[0].rows.map((entry, i) => ({ ...entry, position: i + 1 }));
  const table = { source: "SportScore", season: SEASON, tables: [{ rows }] };
  for (const [seconds, headers, age] of [
    [59, {}, 59],
    [5, { age: "21" }, 26],
    [5, { date: new Date(now - 49_000).toUTCString() }, 49],
    [45, { age: "25" }, 70],
    [2, { age: "-1", date: "bad" }, 2],
  ]) {
    const { bootstrap } = await home(async (id) => id === LEAGUE ? table : null, {
      featured, tableTiming: { at: now - seconds * 1000, headers },
    });
    assert.equal(bootstrap.createdAt, now);
    assert.deepEqual(bootstrap.pointsTaken[SEASON][LEAGUE], { [DOCKED.id]: 1 });
    if (age >= 60) assert.equal(bootstrap.resources[key], undefined);
    else {
      assert.equal(bootstrap.resourceUntil[key], now + (60 - age) * 1000);
      assert.equal(bootstrap.resourceTimes[key], now - age * 1000);
    }
  }
});

// A stale catalogue must neither renew an expired position nor backdate a new one.
for (const seconds of [70, 60, 10]) {
  test(`a kept manifest leaves a ${seconds}s-old table its own deadline`, async () => {
    const featured = { leagueId: LEAGUE, season: SEASON, home: FIRST, away: DOCKED };
    const key = "home-competition-table:/api/standings?" + new URLSearchParams({ competition: LEAGUE, season: SEASON });
    const rows = TABLES[LEAGUE].tables[0].rows.map((entry, i) => ({ ...entry, position: i + 1 }));
    const table = { source: "SportScore", season: SEASON, tables: [{ rows }] };
    const { bootstrap } = await home(async (id) => id === LEAGUE ? table : null, {
      featured, manifestAt: now - 120_000, tableTiming: { at: now, headers: { age: String(seconds) } },
    });
    assert.equal(bootstrap.createdAt, now - 120_000);
    assert.deepEqual(bootstrap.pointsTaken[SEASON][LEAGUE], { [DOCKED.id]: 1 });
    if (seconds >= 60) assert.equal(bootstrap.resources[key], undefined);
    else {
      assert.equal(bootstrap.resourceTimes[key], now - seconds * 1000);
      assert.equal(bootstrap.resourceUntil[key], now + (60 - seconds) * 1000);
    }
  });
}

// A production page can miss the positions just after a refresh. It cannot
// control the timing of the shared store. An older copy arrives first, a
// replacement within the page budget wins, a stalled one never blocks points.
test("a fast renewal supplies both positions even when yesterday's deductions resolve first", async () => {
  const featured = { leagueId: LEAGUE, season: SEASON, home: FIRST, away: DOCKED };
  const key = "home-competition-table:/api/standings?" + new URLSearchParams({ competition: LEAGUE, season: SEASON });
  const rows = TABLES[LEAGUE].tables[0].rows.map((entry,i)=>({...entry,position:i+1}));
  const table = { source:"SportScore",season:SEASON,tables:[{rows}] };
  const kept = { [LEAGUE]: table };
  const renewal = await home(async id => {
    if(id!==LEAGUE) return null;
    await new Promise(resolve=>setImmediate(resolve));
    return { ...table, tables:[{ rows:rows.map(r=>({...r, position:rows.length+1-r.position})) }] };
  }, { featured,kept });
  assert.equal(renewal.asked.filter(([id])=>id===LEAGUE).length,1);
  assert.equal(renewal.bootstrap.resources[key]?.tables[0].rows[0].position,rows.length);
  const late = await home(id => id===LEAGUE ? new Promise(()=>{}) : null,{featured,kept});
  assert.equal(late.bootstrap.resources[key],undefined);
  assert.deepEqual(late.bootstrap.pointsTaken[SEASON][LEAGUE],{ [DOCKED.id]:1 });
});
