// The standings tab of a match page: the table is the one the API serves for the match's
// season, read in one request; the season's fixtures are only loaded when there is none.
import test from "node:test";
import assert from "node:assert/strict";
import path from "node:path";
import fs from "node:fs/promises";
import vm from "node:vm";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { defaultI18nStub, resolveI18nStub } from "./support/render-component.mjs";
import * as i18nEngine from "../dashboard/frontend/src/i18n/engine.js";
import { compileSource } from "./support/compile.mjs";
import { mount } from "./support/render-tree.mjs";
import { clubLabel } from "../dashboard/frontend/src/services/club-names.js";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const require = createRequire(path.join(root, "dashboard/package.json"));
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const e = React.createElement;

async function load(file, stubs) {
  const filename = path.join(root, file);
  const code = compileSource(await fs.readFile(filename, "utf8"), filename);
  const mod = { exports: {} };
  vm.runInThisContext("(function(require,module,exports){" + code + "\n})", { filename })(
    (name) => {
      if (name in stubs) return stubs[name];
      const i18n = resolveI18nStub(name);
      if (i18n) return i18n;
      throw new Error("Unexpected import " + name);
    },
    mod,
    mod.exports,
  );
  return mod.exports;
}

const football = () => ({
  season: "2026/2027",
  statusKnown: true,
  catalog: [],
  data: { competitions: [] },
  manifest: { seasons: [{ id: "2025/2026", chunks: [] }, { id: "2026/2027", chunks: [] }], publicationVersion: "42" },
  client: { fixtures: new Map(), catalog: [] },
  href: (url, params) => url + "?" + new URLSearchParams(Object.entries(params).filter(([, value]) => value !== "")),
});

/** CompetitionStandings with its real services; reads are recorded, never sent. */
async function standings(table, reads, source = "SportScore", season, more) {
  const stubs = {
    "../services/club-names.js": { clubLabel },
    // The « i » beside a value (Hint.jsx) renders its name alone here.
    "./Hint.jsx": { Hint: () => null, Term: ({ children }) => children },
    "../components/Hint.jsx": { Hint: () => null, Term: ({ children }) => children },
    "../services/glossary.js": { explain: () => null },
    react: React,
    "next/link": { __esModule: true, default: ({ href, children, prefetch, ...props }) => e("a", { href, ...props }, children) },
    "../hooks/FootballContext.jsx": { get useFootballData() { return this.useFootball; }, get useFootballFilters() { return this.useFootball; }, useFootball: football },
    "./UI.jsx": { Empty: ({ children }) => e("div", { "data-empty": "" }, children), Media: () => null, Skeleton: ({ label }) => e("div", { role: "status" }, label) },
    "./CompetitionSkeleton.jsx": { StandingsTableSkeleton: ({ label }) => e("div", { role: "status", "data-page-loading": "" }, label) },
    "./NationalFlag.jsx": { __esModule: true, default: () => null },
    "./IfOld.jsx": { __esModule: true, default: () => null },
    "../hooks/useStaticRender.js": { useHydrated: () => true },
    "./PhoneFold.jsx": { usePhoneFold: () => ({ fold: {}, toggle: {} }), PhoneFoldToggle: () => null },
    "../services/national-flags.js": { nationalFlagCode: () => null },
    "../services/format.js": { normalizeText: (value) => String(value).toLowerCase(), number: String, date: String, seasonLabel: String },
    "../services/resources.js": {
      useResource: (key, loader, enabled = true) => {
        if (!key.startsWith("sportscore-")) return {};
        reads.push({ key, enabled });
        if (!enabled) return { loading: true };
        loader();
        if (more?.error || more?.loading) return more;
        return { value: { source, ...(season && { season }), tables: table ? [table].flat() : [], ...more } };
      },
      json: (url) => reads.push({ url }),
    },
    "../../../shared/competition-scope.js": await import("../dashboard/shared/competition-scope.js"),
    "../services/uefa-standings.js": await import("../dashboard/frontend/src/services/uefa-standings.js"),
    "../services/standings-clubs.js": await import("../dashboard/frontend/src/services/standings-clubs.js"),
    "../services/league-fates.js": { useLeagueFates: () => ({ value: null }) },
    "../services/cup-worker-client.js": { cupWorkerSnapshot: async (...args) => reads.push({ cup: args }) },
    "../services/cup-catalog.js": await import("../dashboard/frontend/src/services/cup-catalog.js"),
    "../services/catalog-client.js": { associationRanking: async () => [] },
    "../services/competition-selector.js": { FEATURED_EUROPE_IDS: ["l_0bfbkO"], competitionCountry: () => "", isTopFlight: () => false },
    "../hooks/ResearchContext.jsx": { useResearch: () => null },
    "../services/standings-zones.js": await import("../dashboard/frontend/src/services/standings-zones.js"),
    "../services/competition-standings.js": await import("../dashboard/frontend/src/services/competition-standings.js"),
    "../i18n/I18nProvider.jsx": defaultI18nStub,
    "../i18n/engine.js": i18nEngine,
  };
  return (await load("dashboard/frontend/src/components/CompetitionStandings.jsx", stubs)).default;
}

const ROWS = [
  { id: "t_aaaaaa", name: "Alpha", imageUrl: null, position: 1, points: 89, played: 34, wins: 28, draws: 5, losses: 1, goalsFor: 122, goalsAgainst: 36, difference: 86 },
  { id: "t_bbbbbb", name: "Bravo", imageUrl: null, position: 2, points: 73, played: 34, wins: 22, draws: 7, losses: 5, goalsFor: 70, goalsAgainst: 34, difference: 36 },
];
const BUNDESLIGA = { id: "l_1Isor4", name: "Bundesliga", seasons: ["2026/2027", "2025/2026"] };

test("the visible table held during a refresh is not sent as the new bracket table", async t => {
  const read = {}, seen = [];
  const Standings = await standings({ name: "", rows: ROWS }, [], "SportScore", "2026/2027", read);
  const page = await mount(t);
  const render = () => page.render(e(Standings, {
    competition: BUNDESLIGA, season: "2026/2027", matches: [], served: true,
    onStandings: value => seen.push(value),
  }));
  await render();
  assert.equal(seen.at(-1).tables[0].rows[0].points, 89);
  seen.length = 0;
  read.loading = true;
  await render();
  assert.deepEqual(seen, []);
  read.loading = false;
  await render();
  assert.equal(seen.at(-1).tables[0].rows[0].points, 89);
});

test("a past season's table is read from the API, and its rows link to their club without any fixture", async () => {
  const reads = [];
  const Standings = await standings({ name: "Bundesliga", rows: ROWS }, reads, "Vega");
  const html = renderToStaticMarkup(
    e(Standings, { competition: BUNDESLIGA, season: "2025/2026", matches: [], served: true, highlightTeams: [{ id: "t_bbbbbb", name: "Bravo" }] }),
  );
  assert.deepEqual(reads.filter((r) => r.url).map((r) => r.url), ["/api/standings?competition=l_1Isor4&season=2025%2F2026"]);
  assert.equal(reads.find((r) => r.key).enabled, true);
  assert.match(html, /<a[^>]*id=t_aaaaaa[^>]*>[^<]*<span[^>]*>Alpha<\/span><\/a>/);
  assert.match(html, /<tr[^>]*data-match-team="true"[^>]*>(?:(?!<\/tr>).)*Bravo/s);
  assert.doesNotMatch(html, /<tr[^>]*data-match-team="true"[^>]*>(?:(?!<\/tr>).)*Alpha/s);
  assert.match(html, />89</);
  // The base computed it from the results: the page says so, and does not repeat the league's name.
  assert.match(html, /34 matchs pris en compte/);
  assert.match(html, /Classement calculé à partir des résultats disponibles/);
  assert.doesNotMatch(html, /<h3>/);
});

test("an explicit published club ID keeps its link and cannot highlight a namesake", async () => {
  const Standings = await standings({ rows: ROWS }, []);
  const other = { id: "t_cccccc", name: ROWS[0].name, image_url: "another-crest" };
  const html = renderToStaticMarkup(e(Standings, {
    competition: BUNDESLIGA, season: "2026/2027", matches: [{ home_team: other }], highlightTeams: [other], served: true,
  }));
  assert.match(html, /id=t_aaaaaa/);
  assert.doesNotMatch(html, /id=t_cccccc|data-match-team/);
});

test("unrelated names cannot match on two empty keys", async () => {
  const rows = [{ name: "Спартак" }, { name: "Зенит" }, { name: "?" }];
  const Standings = await standings({ rows }, []);
  const html = renderToStaticMarkup(e(Standings, {
    competition: BUNDESLIGA, season: "2026/2027", matches: [], highlightTeams: [rows[1], { name: "—" }], served: true,
  }));
  assert.equal((html.match(/data-match-team/g) || []).length, 1);
  assert.match(html, /data-match-team="true"[^>]*>(?:(?!<\/tr>).)*Зенит/s);
});

test("a result-derived table is kept to plain league formats; an official one is shown as it is", async () => {
  const split = { id: "l_split1", name: "Split League", seasons: ["2026/2027", "2025/2026"] };
  const uneven = [{ ...ROWS[0], played: 38 }, { ...ROWS[1], played: 38 }, { id: "t_cccccc", name: "Charlie", position: 3, points: 40, played: 38, wins: 10, draws: 10, losses: 18, goalsFor: 40, goalsAgainst: 60, difference: -20 }];
  const reads = [];
  // Three clubs, 38 matches each: not a double round-robin, and not a league known to be plain.
  let Standings = await standings({ name: "Split League", rows: uneven }, reads, "Vega");
  let html = renderToStaticMarkup(e(Standings, { competition: split, season: "2025/2026", matches: [], served: true, fixturesLoading: true }));
  assert.doesNotMatch(html, /standings-table/);
  assert.match(html, /Chargement du classement/);
  // The same league, a finished double round-robin (three clubs, four matches each): shown.
  const even = uneven.map((row) => ({ ...row, played: 4 }));
  Standings = await standings({ name: "Split League", rows: even }, reads, "Vega");
  html = renderToStaticMarkup(e(Standings, { competition: split, season: "2025/2026", matches: [], served: true }));
  assert.match(html, /standings-table/);
  assert.match(html, /6 matchs pris en compte/);
  // An official table is never filtered, and carries no such note.
  Standings = await standings({ name: "", rows: uneven }, reads, "SportScore");
  html = renderToStaticMarkup(e(Standings, { competition: split, season: "2025/2026", matches: [], served: true }));
  assert.match(html, /standings-table/);
  assert.doesNotMatch(html, /matchs pris en compte/);
});

test("the current season keeps its read without a season; a cup is not read this way", async () => {
  const reads = [];
  const Standings = await standings({ name: null, rows: ROWS }, reads);
  renderToStaticMarkup(e(Standings, { competition: BUNDESLIGA, season: "2026/2027", matches: [], served: true }));
  assert.deepEqual(reads.filter((r) => r.url).map((r) => r.url), ["/api/standings?competition=l_1Isor4"]);
  reads.length = 0;
  // A European cup of a past season: not the served league table.
  renderToStaticMarkup(
    e(Standings, { competition: { id: "l_0bfbkO", name: "Champions League", seasons: ["2026/2027", "2019/2020"] }, season: "2019/2020", matches: [], served: true }),
  );
  assert.equal(reads.some((r) => r.url), false);
});

test("B1 a season without a table says so, instead of showing the table of the season before", async () => {
  // Brazil on 24 December 2026: 2027 is open, without a match or a table, and the API answers with the latest table it has.
  const brazil = { id: "l_1D8Xrl", name: "Serie A", seasons: ["2027", "2026"] };
  const colombia = { id: "l_1xXulJ", name: "Primera A", seasons: ["2027", "2026"] };
  for (const competition of [brazil, colombia]) {
    const reads = [], sent = [];
    let asked = 0;
    const Standings = await standings({ name: "", rows: ROWS }, reads, "SportScore", "2026");
    let html = renderToStaticMarkup(e(Standings, { competition, season: "2027", matches: [], served: true, onNeedFixtures: () => asked++, onStandings: (value) => sent.push(value) }));
    assert.doesNotMatch(html, /Alpha|standings-table/, competition.name);
    assert.match(html, /data-empty/);
    html = renderToStaticMarkup(e(Standings, { competition, season: "2026", matches: [], served: true }));
    assert.match(html, /Alpha/, "its own season keeps it");
  }
});

test("B2 B4 one season under two labels, or an answer without a season: the table stays", async () => {
  const labels = [["2026", "2026"], ["2026/2027", "2026/2027"], ["2026-2027", "2026/2027"], ["2026", "2026/2027"], [undefined, "2026/2027"]];
  for (const [sent, season] of labels) {
    const Standings = await standings({ name: "", rows: ROWS }, [], "SportScore", sent);
    const html = renderToStaticMarkup(e(Standings, { competition: { ...BUNDESLIGA, seasons: [season, "2025"] }, season, matches: [], served: true }));
    assert.match(html, /Alpha/, `${sent} for ${season}`);
  }
});

test("B3 the rule shared by the page, its bracket and a club's page", async () => {
  const { standingsOfSeason } = await import("../dashboard/frontend/src/services/competition-standings.js");
  const body = { season: "2026", tables: [{ name: "", rows: ROWS }] };
  assert.equal(standingsOfSeason(body, "2026"), body);
  assert.equal(standingsOfSeason(body, "2026/2027"), body);
  assert.equal(standingsOfSeason(body, "2027"), null);
  assert.equal(standingsOfSeason(body, "2025"), null);
  assert.equal(standingsOfSeason({ ...body, season: undefined }, "2027").tables, body.tables);
  assert.equal(standingsOfSeason({ ...body, season: "Intl_Friendlies_2026" }, "Intl_Friendlies_2026").tables, body.tables);
  assert.equal(standingsOfSeason(null, "2027"), null);
  const component = (file) => fs.readFile(path.join(root, "dashboard/frontend/src/components", file), "utf8");
  assert.match(await component("CompetitionEdition.jsx"), /then\(\(body\) => standingsOfSeason\(body, season\)\)/);
  assert.match(await component("StandingsClubProfile.jsx"), /&season=\$\{encodeURIComponent\(season\)\}/);
});

test("without the option nothing changes: a past league season is not read from the API", async () => {
  const reads = [];
  const Standings = await standings({ name: null, rows: ROWS }, reads);
  renderToStaticMarkup(e(Standings, { competition: BUNDESLIGA, season: "2025/2026", matches: [] }));
  assert.equal(reads.find((r) => r.key).enabled, false);
  assert.equal(reads.some((r) => r.url), false);
});

test("a match page asks for the served table and does not load the season's fixtures first", async () => {
  const resources = [];
  let props;
  const MatchStandings = (
    await load("dashboard/frontend/src/components/MatchStandings.jsx", {
      react: React,
      "../hooks/FootballContext.jsx": { get useFootballData() { return this.useFootball; }, get useFootballFilters() { return this.useFootball; }, useFootball: football },
      "../services/resources.js": {
        useResource: (key, loader, enabled = true) => {
          resources.push({ key, enabled });
          return { loading: true };
        },
      },
      "../services/match-resources.js": {
        matchReadSource: () => "native",
        matchResourceKey: (_manifest, kind, subject, ...rest) => [kind, subject.id, ...rest].join(":"),
        validateMatchPublication: () => {},
      },
      "../services/season-snapshot-fixtures.js": { seasonSnapshotFixtures: async () => undefined },
      "../services/format.js": { seasonLabel: String },
      "../i18n/countries.js": { competitionLabel: (c) => c.name },
      "./CompetitionStandings.jsx": {
        __esModule: true,
        default: (received) => {
          props = received;
          return e("div", { "data-standings": "" });
        },
      },
      "./UI.jsx": { Card: ({ children }) => e("section", null, children), Empty: ({ children }) => e("div", null, children), Skeleton: ({ label }) => e("div", { role: "status" }, label) },
    })
  ).default;
  const html = renderToStaticMarkup(
    e(MatchStandings, {
      match: { id: "m_000001", leagueId: "l_1Isor4", league: "Bundesliga", season: "2025/2026", home: { id: "t_aaaaaa", name: "Alpha" }, away: { id: "t_bbbbbb", name: "Bravo" } },
    }),
  );
  assert.match(html, /data-standings/);
  assert.equal(resources.length, 1);
  assert.equal(resources[0].enabled, false, "the fixtures wait until the table asks for them");
  assert.equal(props.served, true);
  assert.equal(typeof props.onNeedFixtures, "function");
  assert.equal(props.fixturesLoading, false);
  assert.deepEqual(props.matches, []);
  assert.deepEqual(props.highlightTeams.map((t) => t.id), ["t_aaaaaa", "t_bbbbbb"]);
});

test("R27 a European league phase computed from the results is shown (§ 65)", async () => {
  const ucl = { id: "l_0bfbkO", name: "Champions League", seasons: ["2026/2027", "2025/2026", "2023/2024"] };
  // 36 clubs after a match night: some have played five matches, the others four.
  const phase = Array.from({ length: 36 }, (_, i) => ({
    id: "t_" + String(i).padStart(6, "0"), name: i === 5 ? "Arsenal" : i === 7 ? "Borussia Dortmund" : "Club " + i,
    imageUrl: null, position: i + 1, points: 36 - i, played: i % 2 ? 4 : 5, wins: 3, draws: 1, losses: 1,
    goalsFor: 10, goalsAgainst: 5, difference: 5,
  }));
  const teams = [{ id: "t_000005", name: "Arsenal" }, { id: "t_000007", name: "Borussia Dortmund" }];
  const reads = [];
  let Standings = await standings({ name: "Champions League", rows: phase }, reads, "Vega");
  let html = renderToStaticMarkup(e(Standings, { competition: ucl, season: "2026/2027", matches: [], served: true, highlightTeams: teams }));
  assert.match(html, /standings-table/);
  assert.match(html, /matchs pris en compte/);
  assert.match(html, /<tr[^>]*data-match-team="true"[^>]*>(?:(?!<\/tr>).)*Arsenal/s);
  assert.match(html, /<tr[^>]*data-match-team="true"[^>]*>(?:(?!<\/tr>).)*Borussia Dortmund/s);
  assert.doesNotMatch(html, /indisponible/);
  // A club with nine matches: not a league phase.
  Standings = await standings({ name: "Champions League", rows: phase.map((row, i) => (i ? row : { ...row, played: 9 })) }, reads, "Vega");
  html = renderToStaticMarkup(e(Standings, { competition: ucl, season: "2026/2027", matches: [], served: true }));
  assert.doesNotMatch(html, /standings-table/);
  // A season of groups (before 2024/2025): a table computed from the results is not UEFA's.
  Standings = await standings({ name: "Champions League", rows: phase }, reads, "Vega");
  html = renderToStaticMarkup(e(Standings, { competition: ucl, season: "2023/2024", matches: [], served: true }));
  assert.doesNotMatch(html, /standings-table/);
});

// docs/audits/2026-12-28/FAILURE_MODES_PAST_OVERALL_TABLES.md
const MLS = { id: "l_0eg6C9", name: "MLS", seasons: ["2026", "2025", "2022"] };
const club = (name, position, points, wins, difference, played = 34) => ({
  id: `t_${name.toLowerCase()}`, name, imageUrl: null, position, points, played, wins, draws: points - 3 * wins, losses: played - wins - (points - 3 * wins), goalsFor: 60, goalsAgainst: 60 - difference, difference,
});
const SHIELD = [club("Philadelphia", 1, 67, 19, 46), club("Losangeles", 2, 67, 21, 28), club("Montreal", 3, 65, 20, 13)];
const drawn = async (competition, season, rows, source = "Vega") => {
  const Standings = await standings({ name: competition.name, rows }, [], source);
  const html = renderToStaticMarkup(e(Standings, { competition, season, matches: [], served: true }));
  return { html, order: [...html.matchAll(/<a[^>]*id=(t_[a-z]+)/g)].map((m) => m[1]) };
};

test("WT-1 WT-6 a finished season of MLS has one table, the club with more wins first on equal points", async () => {
  const { html, order } = await drawn(MLS, "2022", SHIELD);
  assert.match(html, /Classement calculé à partir des résultats disponibles/);
  assert.deepEqual(order, ["t_losangeles", "t_philadelphia", "t_montreal"]);
  assert.match(html, /51 matchs pris en compte/);
});

test("WT-6 Argentina keeps the goal difference", async () => {
  const { order } = await drawn({ id: "l_45VZuL", name: "Liga Profesional", seasons: ["2026", "2024"] }, "2024", SHIELD);
  assert.deepEqual(order, ["t_philadelphia", "t_losangeles", "t_montreal"]);
});

test("WT-2 WT-3 WT-4 a table with an uneven club, of the season in play or of a league that ends in groups is not shown", async () => {
  const uneven = [...SHIELD.slice(0, 2), { ...SHIELD[2], played: 35 }];
  for (const [competition, season, rows] of [
    [MLS, "2022", uneven],
    [MLS, "2026", SHIELD],
    [{ id: "l_3Ci5Cg", name: "Veikkausliiga", seasons: ["2026", "2024"] }, "2024", SHIELD],
  ]) {
    const { html } = await drawn(competition, season, rows);
    assert.doesNotMatch(html, /standings-table/, `${competition.name} ${season}`);
    assert.match(html, /data-empty/);
  }
});

test("WT-5 the official table of a finished season keeps its order", async () => {
  const { html, order } = await drawn(MLS, "2022", SHIELD, "SportScore");
  assert.deepEqual(order, ["t_philadelphia", "t_losangeles", "t_montreal"]);
  assert.doesNotMatch(html, /matchs pris en compte/);
});

// docs/audits/2026-12-28/FAILURE_MODES_GROUP_TABLES.md
const phased = async (competition, season, tables) => {
  const Standings = await standings(tables, [], "Vega", undefined, { format: "split" });
  return renderToStaticMarkup(e(Standings, { competition, season, matches: [], served: true }));
};

test("a named replacement stage stays visible on its own above both versions of the table", async () => {
  const league = { id: "l_split1", name: "National League", seasons: ["2031", "2030"] };
  for (const [name, title] of [["South Central Series", ["South Central Series"]], [league.name, []], ["", []]]) {
    const Standings = await standings([{ name, rows: SHIELD }], [], "Vega", "2030", { format: "split" });
    for (const detailed of [false, true]) {
      const html = renderToStaticMarkup(e(Standings, {
        competition: league, season: "2030", matches: [], served: true, compact: !detailed,
        renderLeague: detailed ? rows => e("table", { "data-rows": rows.length }) : undefined,
      }));
      assert.match(html, detailed ? /data-rows="3"/ : /standings-table/);
      assert.deepEqual([...html.matchAll(/<h3>([^<]*)<\/h3>/g)].map(m => m[1]), title);
      if (title.length) assert.ok(html.indexOf("<h3>") < html.indexOf("<table"));
    }
  }
});

test("GT-2 a group whose points were halved says so, the others do not", async () => {
  const greece = { id: "l_3xwVF2", name: "Super League 1", seasons: ["2026/2027", "2024/2025"] };
  const html = await phased(greece, "2024/2025", [
    { name: "Championship Round", stage: "playoffs", rows: SHIELD },
    { name: "Europe Play-offs", stage: "playoffs", halved: true, rows: SHIELD },
    { name: "", stage: "regular", rows: SHIELD },
  ]);
  assert.deepEqual([...html.matchAll(/<h3>([^<]*)<\/h3>/g)].map((m) => m[1]), ["Groupe Championnat", "Groupe Europe"]);
  assert.equal(html.split("Points de la première phase divisés par deux").length, 2);
  assert.ok(html.indexOf("Points de la première phase") > html.indexOf("Groupe Europe"));
});

test("GT-9 a tournament of a year in two shows its groups and its first phase, each under its name", async () => {
  const colombia = { id: "l_1xXulJ", name: "Primera A", seasons: ["2026", "2025"] };
  const half = (stage) => ["Group A", "Group B", "Regular Season"].map((name) => ({ name, stage, rows: SHIELD }));
  const html = await phased(colombia, "2025", [...half("clausura"), ...half("apertura")]);
  assert.deepEqual([...html.matchAll(/<h3>([^<]*)<\/h3>/g)].map((m) => m[1]), ["Groupe A", "Groupe B", "Saison régulière"]);
});

test("the selected phase uses its fixture count when groups carry different parts of the season", async () => {
  const belgium = { id: "l_2L6d1F", name: "First Division A", seasons: ["2026/2027", "2024/2025"] };
  const html = await phased(belgium, "2024/2025", [
    { name: "Championship Round", stage: "playoffs", rows: SHIELD, matchesCounted: 312 },
    { name: "Relegation Round", stage: "playoffs", rows: SHIELD, matchesCounted: 312 },
    { name: "", stage: "regular", rows: SHIELD, matchesCounted: 240 },
  ]);
  assert.match(html, /312 matchs pris en compte/);
});

test("a closed incomplete league cannot name a winner from its remaining results", async () => {
  const league = { id: "l_1W6idJ", name: "League Two", seasons: ["2028/2029", "2027/2028"] };
  const partial = { name: league.name, rows: SHIELD, incomplete: true };
  const Component = await standings(partial, [], "Vega");
  const game = { id: "m_a", status: "finished", home_team: SHIELD[0], away_team: SHIELD[1], score_home: 2, score_away: 1 };
  const html = renderToStaticMarkup(e(Component, { competition: league, season: "2027/2028", matches: [game], served: true }));
  assert.doesNotMatch(html, /standings-table|Philadelphia/);
  assert.match(html, /data-empty/);
  assert.match((await drawn(league, "2028/2029", SHIELD)).html, /standings-table/);
});

test("a finished USL aggregate retains the server's head-to-head order", async () => {
  const league = { id: "l_3yVUAO", name: "USL Championship", seasons: ["2026", "2025"] };
  const { order } = await drawn(league, "2025", SHIELD);
  assert.deepEqual(order, ["t_philadelphia", "t_losangeles", "t_montreal"]);
});

async function clubProfile(league, read, loaded = [league]) {
  const { compile, src } = await import("./support/render-component.mjs");
  const wrap = ({ children }) => children;
  return (await compile("components/StandingsClubProfile.jsx", {
    "../hooks/FootballContext.jsx": { useFootballData: () => ({ ...football(), allCatalog: [league], data: { competitions: loaded } }) },
    "./BackLink.jsx": { __esModule: true, default: () => null },
    "./UI.jsx": { Card: wrap, Media: () => null, Empty: wrap, AsyncState: ({ resource, children }) => children(resource.value) },
    "./Hint.jsx": { Term: wrap },
    "../services/resources.js": { useResource: read },
    "../services/cup-worker-client.js": await src("services/cup-worker-client.js"),
    "../services/cup-catalog.js": await src("services/cup-catalog.js"),
    "../services/competition-standings.js": await src("services/competition-standings.js"),
  })).default;
}

test("the cup profile reads both tables for the linked season and rejects a different year", async (t) => {
  const league = { id: "l_0bfbkO", name: "Champions League", seasons: ["2026/2027", "2024/2025"] };
  const season = league.seasons[1];
  const saved = { season, tables: [{ rows: [{ ...ROWS[0], position: 9, points: 18 }] }] };
  const updated = { season: league.seasons[0], tables: [{ rows: [{ ...ROWS[0], position: 2, points: 37 }] }] };
  const requests = [];
  t.mock.method(globalThis, "fetch", async (url) => {
    const request = new URL(url, "https://site.test");
    requests.push(request);
    return Response.json(request.pathname === "/api/cup-snapshot" ? saved : updated);
  });
  let loadTable, value;
  const Profile = await clubProfile(league, (_, load) => {
    loadTable = load;
    return { value };
  });
  const render = () => renderToStaticMarkup(e(Profile, { leagueId: league.id, leagueName: league.name, season, name: ROWS[0].name, cup: true }));
  render();
  value = await loadTable();
  assert.match(render(), /<tbody><tr><td>9<\/td><td>18<\/td>/);
  assert.deepEqual(requests.map((r) => r.pathname).sort(), ["/api/cup-snapshot", "/api/standings"]);
  for (const r of requests) assert.equal(r.searchParams.get("season"), season);
  updated.season = "2024-2025";
  value = await loadTable();
  assert.match(render(), /<tbody><tr><td>2<\/td><td>37<\/td>/);
});

test("club fallback and competition share the past MLS order, preserving the current and official order", async () => {
  let value;
  const Profile = await clubProfile(MLS, () => ({ value }));
  for (const [season, source, incomplete, expected] of [
    ["2022", "Vega", false, 1], ["2026", "Vega", false, 2], ["2022", "SportScore", false, 2], ["2022", "Vega", true, null],
  ]) {
    value = { season, source, tables: [{ rows: SHIELD, incomplete }] };
    const html = renderToStaticMarkup(e(Profile, { leagueId: MLS.id, leagueName: MLS.name, season, name: "Losangeles" }));
    const rank = html.match(/<tbody>\s*<tr>\s*<td>(\d+)<\/td>/)?.[1];
    assert.equal(rank ? Number(rank) : null, expected, season + " " + source);
  }
});

test("a past club cannot show an aggregate rank before the season is complete", async () => {
  const league = { id: "l_3UiOcj", name: "League", seasons: ["2026-2027", "2025"] };
  const rows = Array.from({ length: 8 }, (_, i) => club("Team " + i, i + 1, 41 - i, 12 - i, 8 - i, i < 2 ? 27 : 28));
  const value = { season: "2025", source: "Vega", tables: [{ rows }] };
  const Profile = await clubProfile(league, () => ({ value }), []);
  const render = () => renderToStaticMarkup(e(Profile, { leagueId: league.id, season: value.season, name: rows[0].name }));
  assert.doesNotMatch(render(), /<tbody>/);
  value.format = "split";
  assert.match(render(), /<tbody>/);
  delete value.format;
  value.season = "2026/2027";
  assert.match(render(), /<tbody>/);
  value.season = "2025";
  rows.forEach((row) => row.played = 28);
  assert.match(render(), /<tbody>/);
});

test("the historical table can be retried after a failed fixture read", async (t) => {
  const { openPage } = await import("./support/drive-component.mjs");
  const Standings = await standings(null, []);
  const props = { competition: BUNDESLIGA, season: "2025/2026", matches: [], served: true };
  let retries = 0;
  const page = await openPage(t).mount(Standings, { ...props, fixturesLoading: true });
  assert.match(page.html(), /Chargement du classement/);
  await page.render({ ...props, fixturesError: "Partition unavailable", onRetry: () => retries++ });
  assert.match(page.html(), /Partition unavailable/);
  await page.fire((el) => el.type === "button");
  assert.equal(retries, 1);
});

test("a split league retries the unavailable table instead of the fixtures", async (t) => {
  const { openPage } = await import("./support/drive-component.mjs");
  let retries = 0;
  const Standings = await standings(null, [], "Vega", undefined, {
    error: "No table", errorStatus: 503, retry: () => retries++,
  });
  const competition = { id: "l_v0000286", name: "Cyprus", seasons: ["2026/2027", "2025/2026"] };
  const page = await openPage(t).mount(Standings, {
    competition, season: "2025/2026", matches: [], served: true,
    fixturesError: "Partition unavailable", onRetry: () => assert.fail("wrong read"),
  });
  assert.doesNotMatch(page.html(), /Partition unavailable/);
  await page.fire((el) => el.type === "button");
  assert.equal(retries, 1);
});

const schedule = (date) => SHIELD.flatMap((h) => SHIELD.filter((a) => a !== h).map((a) => ({
  id: h.id + a.id, date, status: "finished", home_team: h, away_team: a, score_home: 1, score_away: 0,
})));

test("a league outside the fixed list still needs every historical result for a fallback", async () => {
  const league = { id: "l_v0000337", name: "UAE", seasons: ["2027-2028", "2026-2027"] };
  const games = schedule("2027-04-04");
  const waiting = [...games.slice(1), { ...games[0], status: "not_started", score_home: null, score_away: null }];
  for (const served of [null, { rows: SHIELD }]) {
    const Component = await standings(served, [], "Vega", undefined, served ? null : { errorStatus: 404, error: "No table" });
    const draw = (season, matches) => renderToStaticMarkup(e(Component, { competition: league, season, matches, served: true }));
    assert.doesNotMatch(draw(league.seasons[1], waiting), /standings-table/);
    assert.match(draw(league.seasons[1], games), /standings-table/);
    assert.match(draw(league.seasons[0], waiting), /standings-table/);
    assert.match(draw("2027/2028", waiting), /standings-table/);
  }
});

test("a missing or incomplete historical response cannot fall through to a partial result-based table", async () => {
  const league = { id: "l_1W6idJ", name: "League Two", seasons: ["2028/2029", "2027/2028"] };
  const games = schedule("2027-12-01");
  const Component = await standings(null, [], "Vega");
  const render = (matches, renderLeague) => renderToStaticMarkup(e(Component,
    { competition: league, season: "2027/2028", matches, served: true, renderLeague }));
  for (const matches of [games.slice(1), [...games.slice(1), { ...games[0], status: "not_started", score_home: null, score_away: null }]]) {
    assert.doesNotMatch(render(matches), /standings-table/);
    assert.doesNotMatch(render(matches, () => "fake winner"), /fake winner/);
  }
  assert.match(render(games), /standings-table/);
});
