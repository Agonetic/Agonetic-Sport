// A player's page holds in its HTML his ranks among the players of his position (server/player-first.js). They stayed grey
// until the page's code, then the levels of Europe's clubs, then these players' profiles, had arrived.
//
// Failure modes and expected outcomes (docs/audits/2026-12-29/FAILURE_MODES_PLAYER_FIRST.md):
//  PF-1 The ranks and the number of players are those the page ends on, asked with the question the page asks.
//  PF-2 Under the ranking's minutes nothing is read, and the page says so without waiting for the others.
//  PF-3 A read late or refused leaves the page as it was, in time.
//  PF-4 His club without a level: he is ranked among all. A women's club: among her competitions.
//  PF-5 The ranks hold until his next match ends, twelve hours at most.
//  PF-6 A visitor with other filters does not see them: his question has another key.
//  PF-7 The page's own ranks replace them once they are in.
import test from "node:test";
import assert from "node:assert/strict";
import { defaultI18nStub, React, renderToStaticMarkup } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";
import * as staticRender from "../dashboard/frontend/src/hooks/useStaticRender.js";
import { EMPTY_ADVANCED } from "../dashboard/frontend/src/services/advanced-filters.js";
import { playerCohort } from "../dashboard/frontend/src/services/player-cohort.js";
import { buildCohorts } from "../dashboard/frontend/src/services/scouting.js";
import { aggregateSeason } from "../dashboard/frontend/src/services/season-player.js";

const NOW = Date.parse("2026-12-20T12:00:00Z"), HOUR = 3600_000;
const SEASON = "2026/2027", LEAGUE = "l_4WFCIZ", ID = "p_aaaa00";
const two = (n) => String(n).padStart(2, "0");
const CLUBS = Array.from({ length: 40 }, (_, i) => `t_bbbb${two(i)}`);
const MANIFEST = {
  storage: "aws-relational", publicationVersion: "42", defaultSeason: SEASON,
  seasons: [{ id: SEASON, chunks: [{ leagueId: LEAGUE }] }], competitions: [{ id: LEAGUE, name: "Premier League", country: "ENG" }],
  capabilities: { compactReads: { player: true, players: true }, playerProfiles: true, playerCohortFilters: true, wholeSelection: true, roleGroups: true },
};
/** The season of the player of the club `n`, a defender: six whole matches, each figure his own. */
const season = (n, { played = 6 } = {}) =>
  Array.from({ length: played }, (_, day) => ({
    id: `a_${n}_${day}`, playerId: `p_aaaa${two(n)}`, name: `Player ${n}`, matchId: `m_cccc${two(day)}`, date: `2026-10-${two(day + 1)}`, season: SEASON,
    leagueId: LEAGUE, league: "Premier League", teamId: CLUBS[n], team: `Club ${n}`, minutes: 90, positionId: 33,
    tackles: (n * 7) % 11, interceptions: (n * 3) % 5, clearances: n % 4, recoveries: 3 + (n % 6), touches: 50 + n, chancesCreated: n % 3,
    passesAccurate: 40 + n, passesAttempted: 50 + n, passesFinalThird: n % 9, duelsWon: 5 + (n % 4), duelsLost: 4, blocks: n % 2,
  }));
const NEXT = { id: "m_next01", status: "not_started", date: "2026-12-20", time_utc: "2026-12-20T15:00:00Z" };
const mine = (played = 6, fixtures = []) => ({
  data: {
    appearances: season(0, { played }), teams: [{ id: CLUBS[0], name: "Club 0" }], competitions: [], fixtures,
    matches: season(0, { played }).map(({ matchId: id, date }) => ({ id, date, status: "finished", season: SEASON, leagueId: LEAGUE, home: {}, away: {} })),
  },
  meta: { generation: "42" }, pagination: { page: 1, pages: 1, limit: 100, total: played, generation: "42" },
});
const europe = (over = {}) => ({
  data: {
    season: SEASON, leagues: [{ id: LEAGUE, name: "Premier League" }], levels: {},
    clubs: CLUBS.map((id, i) => ({ id, name: id, leagueId: LEAGUE, level: 1800 - 10 * i })), ...over,
  },
});
const profiles = CLUBS.map((_, n) => aggregateSeason(season(n), `p_aaaa${two(n)}`));
/** The API; `over`: another answer for the addresses that start so, a function is called. `asked`: the players' question. */
const api = (over = {}) => {
  const asked = [];
  const read = async (path) => {
    const { pathname, searchParams } = new URL(path, "http://api");
    if (pathname === "/api/read/players") asked.push(Object.fromEntries(searchParams));
    for (const [part, answer] of Object.entries(over))
      if (pathname === part) return typeof answer === "function" ? answer() : answer;
    if (pathname === "/api/dashboard/manifest") return MANIFEST;
    if (pathname === "/api/read/player") return mine();
    if (pathname === `/api/players/${ID}`) return { data: { id: ID, name: "Player 0" } };
    if (pathname === "/api/clubs/europe") return europe();
    if (pathname === "/api/read/players") {
      const teams = searchParams.get("teams")?.split(",");
      const players = profiles.filter((p) => !teams || teams.includes(p.teamIds[0])).map((profile) => ({ playerId: profile.id, profile }));
      return { data: { players }, meta: { generation: "42" }, pagination: { page: 1, pages: 1, limit: 100, total: players.length, generation: "42" } };
    }
    return null;
  };
  return Object.assign(read, { asked });
};
const refused = () => Promise.reject(new Error("HTTP 503"));

const f = { manifest: MANIFEST, season: SEASON, focus: "europe", compactMode: true, href: (path) => path };
const load = tree({
  "i18n/I18nProvider.jsx": defaultI18nStub,
  "hooks/FootballContext.jsx": { useFootball: () => f, useFootballData: () => f },
  "services/resource-bootstrap.js": { useResourceBootstrap: () => null },
  "hooks/useStaticRender.js": staticRender,
  "components/ApiImage.jsx": { __esModule: true, default: () => null },
  "hooks/ResearchContext.jsx": { useResearch: () => ({ ready: false, isFavorite: () => false }) },
  "next/navigation": { useSearchParams: () => new URLSearchParams(), usePathname: () => "/joueurs", useRouter: () => ({}) },
});
const { playerFirstReader } = load("server/player-first.js");
const { prepareEntityBootstrap } = load("server/entity-bootstrap.js");
const FIRST = `player-first:${SEASON}:${ID}`;
const page = async (over) => {
  const read = api(over);
  const bootstrap = await prepareEntityBootstrap("player", new URLSearchParams({ id: ID }), read, NOW, { timeoutMs: 1800, playerFirstReader });
  return { bootstrap, first: bootstrap.resources[FIRST], asked: read.asked };
};

/** The overview as the page draws it. */
const Overview = load("components/PlayerScoutOverview.jsx").default;
const draw = (props) =>
  renderToStaticMarkup(React.createElement(Overview, { profile: profiles[0], cohorts: buildCohorts([]), ready: false, season: SEASON, matches: [], fixtures: [], ...props }));
const card = (html) => html.slice(html.indexOf('class="ps-pizza"'), html.indexOf('class="ps-tabs"'));
const LEVEL = profiles.slice(0, 31);
const ended = () => card(draw({ ready: true, cohorts: buildCohorts(LEVEL) }));

test("PF-1 the HTML holds the ranks the page ends on, from the same question", async () => {
  const { first, asked } = await page();
  assert.deepEqual([first.peers, first.outside], [31, false]);
  assert.ok(first.ranks.some((rank) => rank.percentile != null));
  assert.equal(card(draw({ first })), ended());
  assert.doesNotMatch(card(draw({ first })), /skeleton/i);
  assert.match(card(draw()), /skeleton/i, "without it, the grey lines");
  assert.equal(asked.length, 1);
  assert.deepEqual(asked[0].teams.split(","), CLUBS.slice(0, 31).sort());
  assert.deepEqual([asked[0].group, asked[0].minTotalMinutes, asked[0].detail, asked[0].whole], ["D", "450", "profile", "1"]);
});

test("PF-2 under the ranking's minutes nobody is read, and the page says so at once", async () => {
  const { first, asked } = await page({ "/api/read/player": mine(4) });
  assert.equal(first, undefined);
  assert.deepEqual(asked, []);
  const few = aggregateSeason(season(0, { played: 4 }), ID);
  assert.doesNotMatch(card(draw({ profile: few })), /skeleton/i);
  assert.equal(card(draw({ profile: few })), card(draw({ profile: few, ready: true })).replace(/<small>.*?<\/small>/, ""));
});

test("PF-3 a late or refused read leaves the page as it was, in time", async () => {
  const late = () => new Promise(() => {});
  for (const path of ["/api/clubs/europe", "/api/read/players"])
    for (const answer of [refused, late, null]) {
      const started = performance.now();
      const { bootstrap, first } = await page({ [path]: answer });
      assert.ok(performance.now() - started < 1700, path);
      assert.equal(first, undefined, path);
      assert.equal(bootstrap.entityReady.seo.name, "Player 0");
      assert.equal(bootstrap.resourceUntil, undefined);
    }
});

test("PF-4 a club without a level, and a women's club", async () => {
  const outside = await page({ "/api/clubs/europe": europe({ clubs: europe().data.clubs.slice(1) }) });
  assert.deepEqual([outside.first.peers, outside.first.outside], [40, true]);
  assert.equal(outside.asked[0].teams, undefined);
  const women = await page({ "/api/clubs/europe": europe({ clubs: [], women: [CLUBS[0]] }) });
  assert.equal(women.asked[0].leagues, LEAGUE);
});

test("PF-5 the ranks hold until the next match ends, twelve hours at most", async () => {
  const until = async (fixtures) => (await page({ "/api/read/player": mine(6, fixtures) })).bootstrap.resourceUntil[FIRST];
  assert.equal(await until([]), NOW + 12 * HOUR);
  assert.equal(await until([NEXT]), Date.parse(NEXT.time_utc) + 105 * 60_000);
});

test("PF-8 while his club has not played, what is kept is used six hours long, and shown twelve hours from its reading", async () => {
  const held = async (hours, fixtures) => {
    const read = api({ "/api/read/player": mine(6, fixtures) }), at = NOW - hours * HOUR;
    const slow = (path) => (/europe|read\/players/.test(path) ? new Promise(() => {}) : read(path));
    slow.kept = async (path, maxAge) => (NOW - at <= maxAge * 1000 ? { body: await read(path), at } : undefined);
    return prepareEntityBootstrap("player", new URLSearchParams({ id: ID }), slow, NOW, { timeoutMs: 1800, playerFirstReader });
  };
  const ended = (hours) => ({ ...NEXT, status: "finished", time_utc: new Date(NOW - hours * HOUR).toISOString() });
  const cases = [[5, []], [7, []], [1.5, [ended(6)]], [3, [ended(6)]], [0.9, [ended(2)]], [1.1, [ended(2)]]];
  const made = await Promise.all(cases.map(([hours, fixtures]) => held(hours, fixtures)));
  assert.deepEqual(made.map((page) => Boolean(page.resources[FIRST])), [true, false, true, false, true, false]);
  assert.equal(made[0].resourceUntil[FIRST], NOW + 7 * HOUR);
});

test("PF-6 the key is that of a visitor who chose nothing", async () => {
  const { first } = await page();
  const filters = { query: "", league: "all", leagues: [], match: "all", minutes: 0, basis: "perMatch", ranking: "all", advanced: EMPTY_ADVANCED };
  const key = (over = {}, scope = {}) =>
    playerCohort({ ...f, ...scope }, { ...filters, ...over }, { id: ID, subject: profiles[0], overview: true, hints: { minTotalMinutes: 450, teams: null } }).key;
  assert.equal(key(), first.key);
  assert.notEqual(key({}, { focus: "all" }), first.key);
  assert.notEqual(key({ league: "l_0ErfuF" }), first.key);
});

test("PF-7 the page's own ranks replace them", async () => {
  const first = { peers: 999, ranks: [] };
  assert.equal(card(draw({ first, ready: true, cohorts: buildCohorts(LEVEL) })), ended());
});
