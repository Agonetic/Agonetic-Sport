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
import { openPage } from "./support/drive-component.mjs";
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

const { ChartGrid } = await compile("components/HomeCommon.jsx", {
  "../services/club-names.js": await src("services/club-names.js"),
  "../services/format.js": await src("services/format.js"),
  "../services/fixtures.js": await src("services/fixtures.js"),
  "../services/match-clock.js": await src("services/match-clock.js"),
});
const stubs = {
  "next/link": { __esModule: true, default: ({ children, href, prefetch, ...rest }) => h("a", { href, ...rest }, children) },
  "./Icon.jsx": { __esModule: true, default: () => null },
  "./UI.jsx": { Media: () => null, Segments: () => null },
  "../hooks/FootballContext.jsx": { useFootballData: () => ({ season: SEASON, manifest: {}, href: (path, query) => `${path}?${new URLSearchParams(query)}` }) },
  "../services/home-insights.js": await src("services/home-insights.js"),
  "../services/format.js": await src("services/format.js"),
  "../services/player-leaderboard.js": await src("services/player-leaderboard.js"),
  "../hooks/useBoxWidth.js": (await src("hooks/useBoxWidth.js")).default,
  "../hooks/useCrestColours.js": { __esModule: true, default: () => ({}) },
  "../services/home-race.js": await src("services/home-race.js"),
  // No projection unless a test brings one: the race is then the one of the matches played.
  "../services/forecasts.js": { seasonProjectionResource: (league) => [league, () => null] },
  "../services/resources.js": { useResource: () => ({ value: null, loading: false }) },
  "./HomeCommon.jsx": { ChartGrid, ChartTip: () => null, Kicker: ({ children }) => children, FormDots: () => null, clubLabel: (name) => name, ordinal: (n) => `${n}e`, relativeDay: () => "Demain", fixtureHref: () => "#" },
  "./HomeGrade.jsx": { countLabel: String },
  // Absent before the fix: the blocks then write what the API sends.
  "../hooks/usePointsTaken.js": await src("hooks/usePointsTaken.js").catch(() => ({})),
};
/** A block of the home as the server draws it, with the points each league took. */
const draw = (component, props, taken) =>
  renderToStaticMarkup(h(ResourceBootstrapContext.Provider, { value: { resources: {}, pointsTaken: { [SEASON]: { [LEAGUE]: taken } } } }, h(component, props)));

/** What the race writes and draws, club by club: points, gap read aloud, the heights of its curve. */
async function race(taken, rows = ROWS) {
  const { default: TitleRace } = await compile("components/HomeTitleRace.jsx", stubs);
  const markup = draw(TitleRace, { tables: [{ leagueId: LEAGUE, played: 14, rows }], competitions: new Map(), initial: LEAGUE }, taken);
  const curves = [...markup.matchAll(/<path d="([^"]+)"[^>]*stroke="([^"]+)"/g)];
  // The leader alone has its club's colour, and its line is drawn last, over the others.
  assert.deepEqual(curves.map(([, , stroke]) => stroke === "var(--club)"), rows.map((_, i) => i === rows.length - 1));
  curves.unshift(curves.pop());
  const written = [...markup.matchAll(/title="(t_\w+)">t_\w+<span class="sr-only">([^<]*)<[\s\S]*?<b>(-?\d+)<\/b>/g)];
  assert.equal(written.length, rows.length);
  return written.map(([, id, gap, points], i) => ({
    id,
    gap,
    points: Number(points),
    curve: curves[i][1].split(/[ML]/).filter(Boolean).map((at) => Number(at.split(",")[1])),
  }));
}
const behind = (diff) => t("home.pointsBehind", { diff });

test("the title chart counts matchdays separately from the clubs in the race", async () => {
  const { default: TitleRace } = await compile("components/HomeTitleRace.jsx", stubs);
  for (const played of [1, 2]) {
    const rows = [club("a", ...[3, 6].slice(0, played)), club("b", ...[0, 0].slice(0, played))];
    const html = draw(TitleRace, { tables: [{ leagueId: LEAGUE, played, rows }], competitions: new Map(), initial: LEAGUE }, {});
    assert.match(html, played === 1 ? /top 2 après 1 journée"/ : /top 2 après 2 journées"/);
  }
});

test("HP-1: a point taken leaves the race's figure, the end of its curve, its order and its gaps", async () => {
  const [first, docked, third] = await race({ t_docked: 1 });
  assert.deepEqual([first.points, docked.points, third.points], [35, 26, 24]);
  assert.deepEqual([docked.gap, third.gap], [behind(9), behind(11)]);
  // On one scale: 26 is two elevenths of the way from 24 to 35.
  const [top, middle, bottom] = [first, docked, third].map(({ curve }) => curve.at(-1));
  assert.ok(Math.abs((bottom - middle) / (bottom - top) - 2 / 11) < 0.01, `${bottom} ${middle} ${top}`);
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

test("a deduction that creates a tie uses goal difference then goals scored", async () => {
  const rows = [
    { ...club("t_docked", 3, 6), difference: 2, goalsFor: 2 },
    { ...club("t_first1", 3, 4), difference: 3, goalsFor: 3 },
    { ...club("t_other1", 3, 4), difference: 2, goalsFor: 4 },
    club("t_last11", 0, 0),
  ];
  assert.deepEqual((await race({ t_docked: 2 }, rows)).map((r) => r.id), ["t_first1", "t_other1", "t_docked", "t_last11"]);
});

test("a new tie uses the reader's folded name, spelling and id", () => {
  const { officialRace } = stubs["../services/home-race.js"];
  const rows = [
    { ...club("t_accent", 3, 6, 7), name: "Álpha" },
    { ...club("t_zed001", 3, 6), name: "Zulu" },
    { ...club("t_alph02", 3, 5), name: "Alpha" },
    { ...club("t_alph01", 3, 4), name: "Alpha" },
  ].map((team) => ({ ...team, difference: 2, goalsFor: 4 }));
  const taken = new Map([["t_accent", 3], ["t_zed001", 2], ["t_alph02", 1]]);
  assert.deepEqual(officialRace(table(rows), taken).map((row) => row.id), ["t_alph01", "t_alph02", "t_accent", "t_zed001"]);
});

test("the chart keeps zero, a prior high, and a negative final total inside the plot", async () => {
  const rows = [club("t_first1", 3, 6), club("t_other1", 1, 4), club("t_third1", 0, 3), club("t_docked", 0, 0)];
  const results = await race({ t_docked: 6 }, rows);
  const last = results.at(-1);
  assert.equal(last.points, -6);
  assert.ok(last.curve.at(-1) > last.curve[0]);
  // The unmeasured plot is 254 high with 12 above, 22 below.
  assert.ok(results.flatMap((r) => r.curve).every((y) => y >= 12 && y <= 232), JSON.stringify(results));
});

const table = (rows = ROWS, teamCount = rows.length) => ({ leagueId: LEAGUE, played: 14, teamCount, rows });
const showing = (league) => ({ tables: [league], competitions: new Map(), initial: LEAGUE });

test("a club with no games yet has zero points and its pending mark in the race tooltip", async (t) => {
  const page = openPage(t);
  const { default: TitleRace } = await compile("components/HomeTitleRace.jsx", {
    ...stubs,
    "../hooks/usePointsTaken.js": { usePointsTaken: () => new Map() },
    "./HomeCommon.jsx": { ...stubs["./HomeCommon.jsx"], ChartTip: ({ children }) => children },
  });
  const empty = { ...club("t_other1"), points: 0 };
  const race = await page.mount(TitleRace, showing(table([FIRST, DOCKED, THIRD, empty])));
  const chart = race.find((e) => e.props.teams);
  const plot = await page.mount(chart.type, chart.props);
  await plot.fire((e) => e.type === "svg", "onPointerMove", {
    clientX: 59, currentTarget: { getBoundingClientRect: () => ({ left: 0, width: 520 }) },
  });
  assert.match(plot.html(), /class="home-tip-row is-pending"><i[^>]*><\/i>t_other1<b>0 [^<]+<small>/);
});

test("the sixth place in a partial race must survive the deduction before it is shown", async () => {
  const { default: TitleRace } = await compile("components/HomeTitleRace.jsx", stubs);
  const rows = [...ROWS, club("t_fifth1", 10), club("t_sixth1", 7), club("t_7place", 6)];
  const shown = (entries, taken) => {
    const markup = draw(TitleRace, showing(table(entries, rows.length)), taken);
    return [...markup.matchAll(/title="(t_\w+)"/g)].map((m) => m[1]);
  };
  const firstSix = rows.slice(0, 6);
  const ids = firstSix.map((club) => club.id);
  assert.deepEqual(shown(firstSix, {}), ids);
  assert.deepEqual(shown(firstSix, { t_sixth1: 2 }), ids.slice(0, -1));
  assert.deepEqual(shown(rows, { t_sixth1: 2 }), [...ids.slice(0, -1), "t_7place"]);
});

test("points, gaps and race endpoints stay blank until the official table has answered", async () => {
  const { default: TitleRace } = await compile("components/HomeTitleRace.jsx", stubs);
  const display = (taken) => draw(TitleRace, showing(table()), taken).split("</style>").at(-1);
  const pending = display(undefined);
  assert.ok(!pending.includes(behind(8)));
  assert.doesNotMatch(pending, /<b>27<\/b>|<path |<circle /);
  assert.ok(display({}).includes(behind(8)));
  assert.ok(display({ t_docked: 1 }).includes(behind(9)));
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
  const said = (taken) => draw(SeasonTables, { ...showing(table()), streak, defences: [], now }, taken);
  const line = (points) => t("home.streakLead", { rank: "2e", comp: "", points, played: 14 });
  assert.ok(said({ t_docked: 1 }).includes(line(26)));
  assert.ok(said({}).includes(line(27)));
});

test("streak and defence cards follow the same ranks as the race, including missing ranks", async () => {
  const { default: SeasonTables } = await compile("components/HomeSeasonTables.jsx", stubs);
  const streak = { ...DOCKED, leagueId: LEAGUE, streak: 7, rank: 2, played: 14 };
  const defence = { ...THIRD, leagueId: LEAGUE, rank: 3, played: 14, goalsAgainst: 7, cleanSheets: 8, perGame: 0.5 };
  const cards = (taken, tables = [table()]) => draw(SeasonTables, {
    tables, streak, defence, defences: [defence], competitions: new Map(), now,
  }, taken);
  const line = (rank, points) => t("home.streakLead", { rank, comp: "", points, played: 14 });
  assert.ok(cards({}).includes(line("2e", 27)));
  assert.match(cards({}), /<dd>3e<\/dd>/);
  const adjusted = cards({ t_docked: 4 });
  assert.ok(adjusted.includes(line("4e", 23)));
  assert.match(adjusted, /<dd>2e<\/dd>/);
  const pending = cards(undefined);
  assert.ok(!pending.includes(line("2e", 27)));
  assert.doesNotMatch(pending, /<dd>3e<\/dd>/);
  const missing = cards({ t_docked: 4 }, []);
  assert.ok(missing.includes(line("—", 23)));
  assert.doesNotMatch(missing, /<dd>3e<\/dd>/);
});

for (const [card, main, other] of [["hasFinishing", "clinical", "wasteful"], ["hasScorers", "goals", "assists"]]) {
  test(card + " opens a populated category and keeps a valid choice on refresh", async (t) => {
    const page = openPage(t);
    const { default: SeasonTables } = await compile("components/HomeSeasonTables.jsx", stubs);
    const candidate = { playerId: "p_test01", name: "One", team: "A", goals: 2, assists: 1, apps: 5, xg: 3, xa: 1 };
    const leads = (a, b) => ({ [main]: a, [other]: b });
    const cards = await page.mount(SeasonTables, {
      [card]: true, leaders: leads([], [candidate]), scopeIds: [LEAGUE],
    });
    const element = cards.find((e) => e.props.leaders);
    const panel = await page.mount(element.type, element.props);
    const choice = (e) => e.props.items;
    const active = (key) => {
      assert.equal(panel.find(choice).props.value, key);
      assert.ok(panel.html().includes('data-player-id="p_test01"'));
      const link = panel.find((e) => e.props.className === "inline-link home-trend-more");
      assert.equal(link.props.prefetch, false);
      const params = new URL(link.props.href, "https://example.test").searchParams;
      assert.deepEqual([params.get("ranking"), params.get("league"), params.get("season")], [key, LEAGUE, SEASON]);
    };
    active(other);
    const render = (a, b) => panel.render({ ...element.props, leaders: leads(a, b) });
    await render([candidate], [candidate]);
    await panel.fire(choice, "onChange", other);
    await render([candidate], [candidate]);
    active(other);
    await render([candidate], []);
    active(main);
  });
}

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
