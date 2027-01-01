// What sums a club up under its league's name, the text of a search result or of a shared link and the image beside it,
// counts that league alone, at its official points. On main every competition was added up: on 30 December 2026 Arsenal,
// 38 points in the Premier League, read « Premier League · 14V 7N 2D (49 pts) ». Its season report: report-data.test.mjs.
import test from "node:test";
import assert from "node:assert/strict";
import { compile } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";
import * as brandMark from "../dashboard/frontend/src/brand-mark.js";
import * as format from "../dashboard/frontend/src/services/format.js";
import { prepareEntityBootstrap } from "../dashboard/frontend/src/server/entity-bootstrap.js";
import { loadReport } from "../dashboard/frontend/src/server/report-data.js";
import { clubPowerKey } from "../dashboard/frontend/src/services/club-resources.js";
import { entityJsonLd, entityMetadata } from "../dashboard/frontend/src/server/seo.js";

const NOW = Date.parse("2026-12-30T12:00:00Z");
const SEASON = "2026/2027";
const CLUB = "t_aaaaa1";
const LEAGUE = { id: "l_3FJFUl", name: "Ligue 1", country: "FRA" };
const EUROPE = { id: "l_0bfbkO", name: "Champions League", country: "UEFA" };
// Half of the published cups have no country, and the API gives the competitions by id: this one comes first.
const CUP = { id: "l_0aaaaa", name: "Coupe de France", country: null };
const NO_TABLE = { id: "l_v9999999", name: "Division 2", country: "FRA" };
const MANIFEST = {
  storage: "aws-relational",
  publicationVersion: "42",
  defaultSeason: SEASON,
  seasons: [{ id: SEASON }, { id: "2025/2026" }],
  competitions: [],
  capabilities: { compactReads: { club: true } },
};
const NAMES = { [CLUB]: "Marseille", t_aaaaa2: "Lens", t_aaaaa3: "Brest", t_aaaaa4: "Nice" };
const side = (id, score, xg) => ({ id, name: NAMES[id], imageUrl: null, score, xg });
const game = (n, league, home, away, hs, as, xg = [1, 1]) => ({
  id: `m_aaaaa${n}`, date: `2026-1${n % 3}-0${n}`, status: "finished", leagueId: league.id, league: league.name,
  home: side(home, hs, xg[0]), away: side(away, as, xg[1]),
});
/** Three matches of the league (two won, one lost: 5–2, 6 points), then three of the cups, all won. */
const played = (league) => [
  game(1, league, CLUB, "t_aaaaa2", 2, 0, [2, 0.5]),
  game(2, league, "t_aaaaa3", CLUB, 1, 3, [0.5, 3]),
  game(3, league, "t_aaaaa4", CLUB, 1, 0, [1, 1]),
  game(4, EUROPE, CLUB, "t_aaaaa2", 4, 0),
  game(5, EUROPE, CLUB, "t_aaaaa3", 4, 0),
  game(6, CUP, CLUB, "t_aaaaa4", 4, 0),
];
const clubRead = (league = LEAGUE, matches = played(league)) => ({
  data: { teams: [{ id: CLUB, name: NAMES[CLUB], country: "FRA" }], competitions: [CUP, EUROPE, league], matches, fixtures: [], appearances: [] },
  meta: { generation: "42" },
  pagination: { page: 1, pages: 1, total: matches.length },
});
/** The league's official table: `taken` points off the club. */
const table = (taken) => ({
  source: "SportScore",
  tables: [{ rows: [
    { id: CLUB, wins: 2, draws: 0, losses: 1, played: 3, points: 6 - taken },
    { id: "t_aaaaa2", wins: 1, draws: 1, losses: 1, played: 3, points: 4 },
    { id: "t_aaaaa3", wins: 0, draws: 1, losses: 2, played: 3, points: 1 },
  ] }],
});
/** The API's own table, worked out from the matches: `deducted`, the points it says were taken, in an ended season. */
const ownTable = (deducted) => {
  const answer = table(deducted || 0);
  if (deducted) answer.tables[0].rows[0].deducted = deducted;
  return { ...answer, source: "Vega" };
};
/** The page of the club, and the addresses it asked for. `standings`: the answer of the table's address; `kept`: the last
 * one kept. */
async function made({ league, read = clubRead(league), standings = () => table(1), kept, season } = {}) {
  const asked = [];
  const api = async (url) => {
    asked.push(url);
    if (url.startsWith("/api/dashboard/manifest")) return MANIFEST;
    if (url.startsWith("/api/read/club?")) return read;
    if (url.startsWith("/api/rankings/power?")) return { rows: [{ teamId: CLUB, elo: 1700, rank: 9 }] };
    if (url.startsWith("/api/standings?")) return standings();
    throw new Error("HTTP 503");
  };
  api.kept = async (url) => (kept && url.startsWith("/api/standings?") ? { body: kept, at: Date.now() - 3600_000 } : undefined);
  const page = await prepareEntityBootstrap("club", new URLSearchParams({ id: CLUB, ...(season && { season }) }), api, NOW);
  return { ready: page.entityReady, seo: page.entityReady.seo, asked: asked.filter((url) => url.startsWith("/api/standings")) };
}
const text = (node) => {
  if (node == null || typeof node === "boolean") return "";
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(text).join(" ");
  return typeof node.type === "function" ? text(node.type(node.props)) : text(node.props?.children);
};
const { ogCard } = await compile("server/og-cards.jsx", {
  "../brand-mark.js": brandMark,
  "../services/format.js": format,
});
const card = (ready, lang = "fr") => text(ogCard("club", ready, {}, lang)).replace(/\s+/g, " ");

test("a former club key uses the current club's matches, rank and deductions at the old address", async () => {
  const id = "t_old52a";
  const open = async (actor) => {
    const read = async (path) => {
      if (path === "/api/dashboard/manifest") return MANIFEST;
      if (path.startsWith("/api/read/club?")) {
        const page = clubRead();
        page.data.meta = { actor };
        return page;
      }
      if (path.startsWith("/api/rankings/power?")) return { rows: [{ teamId: CLUB, rank: 9, elo: 1700 }] };
      if (path.startsWith("/api/standings?")) return table(1);
      return null;
    };
    return prepareEntityBootstrap("club", new URLSearchParams({ id }), read, NOW);
  };
  const page = await open({ kind: "club", id, resolvedId: CLUB });
  assert.equal(page?.entityReady.id, id);
  assert.deepEqual(page.entityReady.seo, (await made()).seo);
  assert.equal(page.resources[clubPowerKey(SEASON, id)].rank, 9);
  // Neither a common opponent nor another club's response is evidence for an alias.
  assert.equal(await open({ kind: "club", id }), null);
  assert.equal(await open({ kind: "club", id: "t_aaaaa2", resolvedId: CLUB }), null);
});

test("a domestic cup cannot displace a known league in the report, projection or page summary", async () => {
  const cup = { ...CUP, country: "FRA", kind: "cup" };
  for (const [count, country] of [[1, "FRA"], [3, "FRA"], [3, null]]) {
    const league = { ...LEAGUE, kind: "league", country };
    const matches = [
      game(1, league, CLUB, "t_aaaaa2", 2, 0),
      ...Array.from({ length: count }, (_, n) => game(n + 2, cup, CLUB, "t_aaaaa3", 1, 0)),
    ];
    const read = clubRead(league, matches);
    read.data.competitions = [cup, league];
    const asked = [];
    const report = await loadReport(CLUB, {
      season: "2025/2026",
      get: async (path, query) => {
        if (path === "/api/dashboard/manifest") return MANIFEST;
        if (path === "/api/teams/" + CLUB) return { data: { id: CLUB } };
        if (path === "/api/read/club") return read;
        if (path === "/api/forecasts/season") asked.push(query.competition);
        return null;
      },
    });
    assert.deepEqual([report.club.league, asked, report.record.matches], [league.name, [league.id], matches.length]);
    const { seo } = await made({ read });
    assert.deepEqual([seo.league, seo.played], [league.name, 1]);
  }
});

test("a club's text and image count its league alone, less the points it was docked", async () => {
  const { ready, seo, asked } = await made();
  assert.deepEqual(
    [seo.league, seo.played, seo.wins, seo.draws, seo.losses, seo.points, seo.goalsFor, seo.goalsAgainst, seo.xgFor],
    ["Ligue 1", 3, 2, 0, 1, 5, 5, 2, 2],
  );
  assert.equal(
    entityMetadata("club", CLUB, ready, "fr").description,
    "Ligue 1 · 2V 0N 1D (5 pts) · 5 buts marqués, 2 encaissés · Power Ranking #9 (1700).",
  );
  assert.equal(entityJsonLd("club", CLUB, ready).memberOf.name, "Ligue 1");
  assert.match(card(ready), /2-0-1 5 pts · 3 /);
  assert.match(card(ready), /5 \/ 2/);
  // One read of the table, at the address of the club's page.
  assert.deepEqual(asked, [`/api/standings?${new URLSearchParams({ competition: LEAGUE.id, season: SEASON })}`]);
});

test("nothing docked, or no table at all: the points of its league's matches", async () => {
  assert.equal((await made({ standings: () => table(0) })).seo.points, 6);
  // The API has no table of this season (a 404 reaches the page as null).
  assert.equal((await made({ standings: () => null })).seo.points, 6);
  const { seo, asked } = await made({ league: NO_TABLE });
  assert.deepEqual([seo.league, seo.points, asked], ["Division 2", 6, []]);
});

test("the league's table does not answer: no points rather than points it may not have", async () => {
  const { ready, seo } = await made({ standings: () => Promise.reject(new Error("HTTP 503")) });
  assert.deepEqual([seo.points, seo.wins, seo.played], [null, 2, 3]);
  for (const lang of ["fr", "en", "es", "de", "it", "nl", "pt", "ru"]) {
    assert.doesNotMatch(entityMetadata("club", CLUB, ready, lang).description, /null|undefined|NaN|\(\s*(pts?|Pkt|pnt|очк)/);
    assert.doesNotMatch(card(ready, lang), /null|undefined|NaN/);
  }
});

test("after a match the API gives its own table, which says nothing of what was taken: the last official one does", async () => {
  assert.equal((await made({ standings: () => ownTable() })).seo.points, null);
  assert.equal((await made({ standings: () => ownTable(), kept: table(1) })).seo.points, 5);
  // It was read then: the next answer is waited for.
  assert.equal((await made({ standings: () => table(1), kept: ownTable() })).seo.points, 5);
  // An ended season has no other, and says there what it can confirm.
  const season = "2025/2026";
  assert.equal((await made({ season, standings: () => ownTable() })).seo.points, 6);
  assert.equal((await made({ season, standings: () => ownTable(2) })).seo.points, 4);
});

test("a match awarded by a ruling counts, as in the league's table", async () => {
  const read = clubRead(NO_TABLE);
  const { id, name, ...side } = { id: CLUB, name: NAMES[CLUB], image_url: null };
  read.data.fixtures = [{ id: "m_aaaaa9", date: "2026-10-24", status: "awarded", league: { id: NO_TABLE.id, name: NO_TABLE.name },
    home_team: { id: "t_aaaaa2", name: "Lens", ...side }, away_team: { id, name, ...side }, score_home: 0, score_away: 3 }];
  const { seo } = await made({ league: NO_TABLE, read });
  assert.deepEqual([seo.played, seo.wins, seo.points, seo.goalsFor], [4, 3, 9, 8]);
});

test("a club whose league is not covered: its European cup counts from the league phase on, as its table does", async () => {
  const cup = (n, home, away, hs, as, roundName, hasPlayoff = false) => ({ ...game(n, EUROPE, home, away, hs, as), roundName, hasPlayoff });
  const read = clubRead(EUROPE, [
    cup(1, CLUB, "t_aaaaa2", 4, 0, "Qualifying", null),
    cup(2, "t_aaaaa2", CLUB, 0, 4, "Qualifying", null),
    cup(3, CLUB, "t_aaaaa3", 2, 1, "1"),
    cup(4, "t_aaaaa4", CLUB, 1, 1, "League Stage - Round 2"),
    cup(5, CLUB, "t_aaaaa4", 5, 0, "Round of 16", true),
  ]);
  const { seo } = await made({ read, standings: () => null });
  assert.deepEqual([seo.league, seo.played, seo.wins, seo.draws, seo.losses, seo.points, seo.goalsFor], ["Champions League", 2, 1, 1, 0, 4, 3]);
});

test("a league without xG: the image does not say « all competitions » of its goals", async () => {
  const { ready } = await made();
  const image = card({ ...ready, seo: { ...ready.seo, xgFor: null } });
  assert.match(image, /5 \/ 2/);
  assert.doesNotMatch(image, /Toutes compétitions/);
});

test("a report's first image, under its league's place and points, says that its record counts every competition", () => {
  const { card: reportCard } = tree({ "brand-mark.js": brandMark })("server/report-cards.jsx");
  const report = { kind: "club", id: CLUB, season: SEASON, club: { name: "Marseille", league: "Ligue 1" }, outlook: { position: 2, points: 26 }, form: [],
    record: { matches: 21, wins: 12, draws: 1, losses: 8, goalsFor: 38, goalsAgainst: 25, xgFor: 37.2, xgAgainst: 27.9 } };
  assert.match(text(reportCard(report, 1, {}, "fr")).replace(/\s+/g, " "), /2e de Ligue 1 · 26 pts.*Toutes compétitions.*21.*12-1-8/);
});
