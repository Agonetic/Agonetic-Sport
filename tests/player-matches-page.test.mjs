// A player's matches come with their page (docs/audits/2026-12-26/FAILURE_MODES_PLAYER_MATCHES.md: the numbers in the
// names).
import test from "node:test";
import assert from "node:assert/strict";
import { requireLocal as local } from "./support/compile.mjs";
import * as i18nConfig from "../dashboard/frontend/src/i18n/config.js";
import { prepareEntityBootstrap } from "../dashboard/frontend/src/server/entity-bootstrap.js";
import { preparePlayerMatches } from "../dashboard/frontend/src/server/player-matches-bootstrap.js";
import * as homePrefs from "../dashboard/frontend/src/services/home-bootstrap-preferences.js";
import * as playerMatchesPage from "../dashboard/frontend/src/services/player-matches-page.js";
import { publicPathname } from "../dashboard/frontend/src/services/route-data.js";
import * as relay from "../dashboard/frontend/src/services/relay.js";
import * as viewPages from "../dashboard/frontend/src/services/view-pages.js";
import * as visitorOffer from "../dashboard/frontend/src/services/visitor-offer.js";
import { compile, React, renderToStaticMarkup } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";

const { playerMatchesKey, playerMatchesQuery, playerMatchesSegment } = playerMatchesPage;
const { NextRequest, NextResponse } = local("next/server");
const { proxy } = await compile("../proxy.js", {
  "next/server": { NextResponse },
  "./src/i18n/config.js": i18nConfig,
  "./src/services/home-bootstrap-preferences.js": homePrefs,
  "./src/services/player-matches-page.js": playerMatchesPage,
  "./src/services/account-switch.js": await import("../dashboard/frontend/src/services/account-switch.js"),
  "./src/services/assistant-country.js": await import("../dashboard/frontend/src/services/assistant-country.js"),
  "./src/services/assistant-path.js": await import("../dashboard/frontend/src/services/assistant-path.js"),
  "./src/services/relay.js": relay,
  "./src/services/view-pages.js": viewPages,
  "./src/services/visitor-offer.js": visitorOffer,
});

const ID = "p_2Hn7OB",
  SEASON = "2026/2027",
  CLUB = "t_41iFW3",
  LEAGUE = "l_3FJFUl";
const NOW = Date.parse("2026-12-26T15:00:00Z");
const group = JSON.stringify([SEASON, CLUB]);
const ask = (values) => new URLSearchParams(values);
const served = (query, { rsc = false, lang = "fr" } = {}) => {
  const answer = proxy(
    new NextRequest(`https://site.test/joueurs/matchs?${query}`, {
      headers: { cookie: `vega.lang=${lang}`, ...(rsc ? { rsc: "1" } : {}) },
    }),
  );
  return new URL(answer.headers.get("x-middleware-rewrite")).pathname;
};

test("PM1 the addresses the site writes have their own page, in every language, and give back the same query", () => {
  for (const [values, segment] of [
    [{ id: ID, season: SEASON }, `${ID}~2026-2027`],
    [{ id: ID, season: "2024/2025", matchGroup: group, playerView: "stats" }, `${ID}~2026-2027~${CLUB}`],
    [{ id: ID, matchGroup: group, matchCompetition: JSON.stringify(LEAGUE) }, `${ID}~2026-2027~${CLUB}~${LEAGUE}`],
  ]) {
    assert.equal(playerMatchesSegment(ask(values)), segment);
    const query = playerMatchesQuery(encodeURIComponent(segment));
    assert.equal(query.get("matchGroup"), values.matchGroup ?? null);
    assert.equal(query.get("matchCompetition"), values.matchCompetition ?? null);
    assert.equal(query.get("season"), SEASON);
    for (const lang of ["fr", "en", "es", "de", "it", "nl", "pt", "ru"])
      assert.equal(served(ask(values), { lang }), `/loc/${lang}/joueurs/matchs/e/${segment}`);
  }
});

test("PM2 every other address keeps the page the browser makes", () => {
  for (const values of [
    { id: ID },
    { id: ID, season: "2026-2027" },
    { id: "p_nobody1", season: SEASON },
    { id: ID, season: SEASON, from: "2026-10-01" },
    { id: ID, season: SEASON, v: "12" },
    { id: ID, careerGroup: "clubs", careerKey: CLUB, season: SEASON },
    { id: ID, season: SEASON, matchGroup: `["${SEASON}", "${CLUB}"]` },
    { id: ID, season: SEASON, matchGroup: JSON.stringify([SEASON, "Club sans numéro"]) },
    { id: ID, season: SEASON, matchGroup: "[" },
    { id: ID, season: SEASON, matchCompetition: JSON.stringify(LEAGUE) },
    { id: ID, matchGroup: group, matchCompetition: "null" },
  ])
    assert.equal(served(ask(values)), "/loc/fr/joueurs/matchs", JSON.stringify(values));
  // A link followed on the site: the browser has the code and the catalogue.
  assert.equal(served(ask({ id: ID, season: SEASON }), { rsc: true }), "/loc/fr/joueurs/matchs");
  for (const segment of ["", "x", `${ID}~2026-2027~${CLUB}~x`, `${ID}~2026-2027~~${LEAGUE}`, "%", `${ID}~2026-2027~`])
    assert.equal(playerMatchesQuery(segment), null, segment);
});

test("PM3 the internal address is never public", () => {
  const inside = `/loc/fr/joueurs/matchs/e/${ID}~2026-2027~${CLUB}`;
  assert.equal(publicPathname(inside), "/joueurs/matchs");
  const to = new URL(proxy(new NextRequest(`https://site.test${inside}`)).headers.get("location"));
  assert.equal(to.pathname, "/joueurs/matchs");
  assert.deepEqual([to.searchParams.get("id"), to.searchParams.get("matchGroup")], [ID, group]);
});

const matches = [1, 2, 3].map((n) => ({
  id: `m_00000${n}`, season: SEASON, date: `2026-10-0${n}`, status: "finished", leagueId: n < 3 ? LEAGUE : "l_0bfbkO",
  league: n < 3 ? "Ligue 1" : "Champions League",
  home: { id: CLUB, name: "Paris", score: n }, away: { id: "t_000002", name: `Adversaire ${n}`, score: 0 },
}));
const read = (rows = matches) => ({
  meta: { currentSeason: SEASON, actor: { kind: "player", id: ID }, actorScope: "all", complete: true, generation: "7" },
  matches: rows, fixtures: [], metrics: [], competitions: [], teams: [{ id: CLUB, name: "Paris" }],
  appearances: rows.map((m) => ({
    id: `${m.id}:${ID}`, playerId: ID, matchId: m.id, teamId: CLUB, team: "Paris", leagueId: m.leagueId, league: m.league,
    season: SEASON, date: m.date, minutes: 90, name: "Le Gardien",
  })),
});
const manifest = { storage: "aws-relational", publicationVersion: "7", defaultSeason: SEASON, capabilities: {}, seasons: [{ id: SEASON, chunks: [] }] };
const prepared = (data = read(), season = SEASON) => async (kind, search) => {
  assert.equal(kind, "player");
  assert.equal(search.get("season"), SEASON);
  return {
    resourceTimes: { "compact-actor:player:x": NOW },
    now: NOW, createdAt: NOW - 1000, state: { season },
    resources: { manifest, ...(data && { "compact-actor:player:x": data }), "player-record:x": { id: ID } },
  };
};

test("PM4 the page is made with the season and the catalogue alone; without them it is today's", async () => {
  const query = ask({ id: ID, matchGroup: group, season: "2024/2025" });
  const made = await preparePlayerMatches(query, prepared());
  const key = playerMatchesKey(ID, SEASON);
  assert.deepEqual(Object.keys(made.resources), ["manifest", key]);
  assert.equal(made.resourceUntil[key], NOW + 86_400_000);
  assert.equal(made.createdAt, NOW - 1000);
  // The API down or late, an unknown player; a season too long to come whole; one the catalogue lacks.
  assert.equal(await preparePlayerMatches(query, async () => null), null);
  assert.equal(await preparePlayerMatches(query, prepared(null)), null);
  assert.equal(await preparePlayerMatches(query, prepared(read(), "2025/2026")), null);
});

/** The page as the server draws it, or as the browser does once its code is there. */
function draw(values, { data = read(), until = NOW + 1000, now = NOW, code = false, answer = { loading: true } } = {}) {
  const real = Date.now;
  Date.now = () => now;
  try {
    const query = ask(values);
    const load = tree({
      "next/navigation": { ...local("next/navigation"), useSearchParams: () => query, usePathname: () => "/joueurs/matchs" },
      "components/Layout.jsx": { __esModule: true, default: ({ children }) => React.createElement("main", null, children) },
      "components/BackLink.jsx": { __esModule: true, default: ({ href }) => React.createElement("a", { href }) },
      "components/PageFeedback.jsx": { __esModule: true, default: () => null },
      "hooks/FootballContext.jsx": {
        useFootball: () => ({ manifest, season: SEASON, filters: {} }),
        useFootballData: () => ({ href: (page) => page }),
      },
      "hooks/useStaticRender.js": { useHydrated: () => code, useStaticQuery: (value) => value, useStaticTime: (value) => value },
      "services/resources.js": { useResource: () => answer, cachedResource: () => undefined },
    });
    const Page = load("views/PlayerMatchesPage.jsx").default;
    const { ResourceBootstrapContext } = load("services/resource-bootstrap.js");
    const key = playerMatchesKey(ID, SEASON);
    const sent = data && { resources: { [key]: data }, resourceUntil: { [key]: until } };
    return renderToStaticMarkup(React.createElement(ResourceBootstrapContext.Provider, { value: sent }, React.createElement(Page)));
  } finally {
    Date.now = real;
  }
}
const rows = (html) => html.match(/class="match-row"/g)?.length ?? 0;

test("PM5 the list is in the HTML, whole, for one club, for one competition; its crests wait for the code", () => {
  const html = draw({ id: ID, season: SEASON });
  assert.equal(rows(html), 3);
  assert.match(html, /3 matchs joués/);
  assert.match(draw({ id: ID, season: SEASON }, { data: read(matches.slice(0, 1)) }), /1 match joué</);
  assert.match(html, /Adversaire 3/);
  assert.equal(rows(draw({ id: ID, matchGroup: group, matchCompetition: JSON.stringify(LEAGUE) })), 2);
  assert.equal(html.includes("<img"), false);
});

test("PM6 a season without a match says so", () => {
  const html = draw({ id: ID, season: SEASON }, { data: read([]) });
  assert.equal(rows(html), 0);
  assert.doesNotMatch(html.replace(/<div class="if-old".*?<\/script>.*?<\/div><\/div>/s, ""), /aria-busy="true"/);
});

test("PM7 a page kept too long hides its list before the code, and drops it with the code", () => {
  assert.match(draw({ id: ID, season: SEASON }), new RegExp(`Date\\.now\\(\\)>${NOW + 1000}`));
  assert.equal(rows(draw({ id: ID, season: SEASON }, { code: true, now: NOW + 500 })), 3);
  const old = draw({ id: ID, season: SEASON }, { code: true, now: NOW + 2000 });
  assert.equal(rows(old), 0);
  assert.match(old, /data-page-loading/);
});

test("PM8 the list stays when its new read fails; without it, today's message", () => {
  const failed = { loading: false, error: "HTTP 503", retry() {} };
  assert.equal(rows(draw({ id: ID, season: SEASON }, { code: true, answer: failed })), 3);
  assert.match(draw({ id: ID, season: SEASON }, { code: true, answer: failed, data: null }), /role="alert"/);
});

test("PM9 a career is never the season the page holds", () => {
  const html = draw({ id: ID, season: SEASON, careerGroup: "clubs", careerKey: CLUB });
  assert.equal(rows(html), 0);
  assert.match(html, /data-page-loading/);
});

/** What the layout's providers are told: whether to leave the page to the one that comes with its own data. */
async function layoutWaits(address, segments) {
  let told;
  const none = { __esModule: true, default: ({ children }) => children ?? null };
  const load = tree({
    "next/navigation": { usePathname: () => address, useSearchParams: () => new URLSearchParams(), useSelectedLayoutSegments: () => segments },
    "hooks/FootballContext.jsx": { FootballProvider: ({ passthroughWhileBootstrapping }) => ((told = passthroughWhileBootstrapping), null), useFootball: () => null },
    "hooks/ResearchContext.jsx": { ResearchProvider: none.default },
    "services/back-navigation.js": { useBackMemory() {} },
    "services/resources.js": { seedBootstrapResources() {} },
    "shared-modules.js": {},
    ...Object.fromEntries(["AccountOnboarding", "AccountSync", "DetailsSeed", "LoadingPage", "PreferencesSync", "ResourceBootstrap", "WebVitalsReporter"].map((name) => [`components/${name}.jsx`, none])),
  });
  renderToStaticMarkup(React.createElement(load("../app/providers.jsx").default));
  return told;
}

test("PM10 only the page that brings its list holds back the layout's catalogue: a career asks for it at once, as before", async () => {
  // Vercel draws a page at its internal path, the browser at the public one: the route's segments are the same.
  for (const address of ["/joueurs/matchs", `/loc/fr/joueurs/matchs/e/${ID}~2026-2027`])
    assert.equal(await layoutWaits(address, ["joueurs", "matchs", "e", `${ID}~2026-2027`]), true, address);
  for (const address of ["/joueurs/matchs", "/loc/fr/joueurs/matchs"])
    assert.equal(await layoutWaits(address, ["joueurs", "matchs"]), false, address);
  assert.equal(await layoutWaits("/clubs", ["clubs"]), true);
});

const HOUR = 3600_000;
const matchQuery = { id: ID, season: SEASON };
const matchKey = playerMatchesKey(ID, SEASON);
const failed = { loading: false, error: "HTTP 503", retry() {} };
async function built({ actor = 0, catalogue = 0, second, headers } = {}) {
  const fetchJson = async (path, options) => {
    if (path.startsWith("/api/dashboard/manifest")) {
      if (catalogue) options.onKept(NOW - catalogue * HOUR);
      return { ...manifest, competitions: [], capabilities: { compactReads: { player: true }, actorSummary: true } };
    }
    if (path === "/api/players/" + ID) return { data: { id: ID, name: "Le Gardien" } };
    if (!path.startsWith("/api/read/player")) return null;
    const tail = new URL(path, "https://api.test").searchParams.has("page");
    const hours = tail ? second : actor;
    if (hours) options.onKept(NOW - hours * HOUR);
    if (headers) options.onHeaders?.(new Headers(headers));
    const data = read(second == null ? matches : tail ? matches.slice(1) : matches.slice(0, 1));
    return { data, meta: data.meta, pagination: { pages: second == null ? 1 : 2 } };
  };
  return preparePlayerMatches(ask(matchQuery), (kind, query) => prepareEntityBootstrap(kind, query, fetchJson, NOW));
}

test("PM8 rebuilding the page after an outage cannot give an old match list a new day", async () => {
  for (const [actor, elapsed, count] of [[49, 0, 0], [25, 0, 0], [0, 25, 0], [0, 0, 3], [23, .5, 3], [23, 1.5, 0]]) {
    const made = await built({ actor });
    const data = made.resources[matchKey], until = made.resourceUntil[matchKey];
    const html = draw(matchQuery, { data, until, now: NOW + elapsed * HOUR, code: true, answer: failed });
    assert.equal(rows(html), count, JSON.stringify({ actor, elapsed }));
    assert.equal(html.includes('role="alert"'), count === 0);
    assert.equal(until, NOW + (24 - actor) * HOUR);
  }
});

test("PM8 the oldest season page counts independently of older catalogue or profile answers", async () => {
  for (const [args, hours] of [[{ actor: 2, second: 49 }, 49], [{ actor: 25, second: 4 }, 25],
    [{ catalogue: 49 }, 0], [{ actor: 4, catalogue: 49 }, 4], [{ headers: { age: String(27 * 3600) } }, 27],
    [{ headers: { date: new Date(NOW - 32 * HOUR).toUTCString(), age: "10" } }, 32]]) {
    const made = await built(args);
    assert.equal(made.resources[matchKey].appearances.length, 3);
    assert.equal(made.resourceUntil[matchKey], NOW + (24 - hours) * HOUR);
    assert.equal(made.resourceTimes?.[matchKey], NOW - hours * HOUR);
  }
});

test("PM8 use the old page time if no season timestamp survived and prefer a successful new read", async () => {
  const made = await preparePlayerMatches(ask(matchQuery), async (...args) => ({
    ...await prepared()(...args), createdAt: NOW - 49 * HOUR, resourceTimes: {},
  }));
  const until = made.resourceUntil[matchKey];
  const answer = { loading: false, value: [{ data: read(matches.slice(0, 1)), season: SEASON }] };
  const html = draw(matchQuery, { code: true, until, answer });
  assert.equal(rows(html), 1);
  assert.doesNotMatch(html, /role="alert"/);
  assert.equal(until, NOW - 25 * HOUR);
});
