import test from "node:test";
import assert from "node:assert/strict";
import { openPage } from "./support/drive-component.mjs";
import { React, renderToStaticMarkup } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";
import { aggregateSeasonPlayers } from "../dashboard/frontend/src/services/season-player.js";

const season = "2026/2027", club = "t_aaaaaa", other = "t_bbbbbb";
const out = "p_aaaaaa", mate = "p_bbbbbb", one = "p_cccccc", two = "p_dddddd";
const candidates = [one, two].map(playerId => ({ playerId, name: playerId, teamId: other }));
const none = () => null, same = key => key, pass = ({ children }) => children;
const stubs = {
  "next/link": pass,
  "i18n/tools.js": { useTools: () => ({ ready: true, tl: same }) },
  "i18n/I18nProvider.jsx": { useI18n: () => ({ t: same, td: same }) },
  "hooks/useBoxWidth.js": () => [null, 640, 380],
  "hooks/FootballContext.jsx": { useFootballData: () => ({ season, href: same }) },
  "hooks/useToolState.js": () => [{ budget: 60, age: 33, joueur: out }],
  "components/UI.jsx": { Empty: pass, Missing: pass, Skeleton: () => "loading", Media: none },
  "components/analysis-styles.js": {},
  "components/SeasonTip.jsx": pass,
  "components/SelectPill.jsx": none,
  "services/duel.js": { duelHref: same },
  "data-url.js": { apiUrl: same },
};
const price = id => ({ id, market_value_eur: 12000000, birth_date: "2008-01-01" });
const gain = id => ({
  in: { id }, estimate: { pointsPerSeason: 1, elo: 8 }, model: { error: 1, eloPerUnit: 5 }
});
const unavailable = status => new Response(null, { status });
const retry = tab => tab.fire(e => e.props.onRetry, "onRetry");

// Exercise the real read hooks. Only individual swap responses identify the outgoing club.
async function market(t, { probe = club, swap = club, ranking, individual, board } = {}) {
  const page = openPage(t);
  const calls = [];
  const read = async url => {
    const { pathname, searchParams } = new URL(url, "https://site.test");
    calls.push(url);
    if (pathname === "/api/read/club")
      return Response.json({ data: { appearances: [out, mate].map(playerId =>
        ({ playerId, name: playerId, teamId: club, minutes: 540, positionId: 2 })) } });
    if (pathname === "/api/rankings/power") return Response.json({ rows: [{ teamId: other }] });
    if (pathname === "/api/rankings/level") return ranking ? ranking() : Response.json({ rows: candidates });
    if (pathname === "/api/forecasts/swap") {
      if (searchParams.has("candidates")) {
        if (individual) return unavailable(400);
        const ids = searchParams.get("candidates").split(",");
        return Response.json({ swaps: ids.map(gain), sheets: ids.map(price) });
      }
      const id = searchParams.get("in");
      return Response.json({ ...gain(id), role: "central_midfielder", club: { id: id === mate ? probe : swap, league: { matches: 38 } } });
    }
    if (pathname.startsWith("/api/players/")) return individual(pathname.split("/").at(-1));
    throw new Error(url);
  };
  const load = tree({ ...stubs, "services/public-api-fetch.js": { publicApiFetch: read, wasPublicApiThrottle: () => false } });
  if (board) {
    const { SwapBoard } = load("components/analysis-boards.jsx");
    return page.mount(SwapBoard, { season, club, out, position: "central_midfielder", own: [{ id: mate, name: "Mate" }] });
  }
  const Signing = load("components/tools/Signing.jsx").default;
  const { type, props } = Signing({ club }).props.children;
  return { tab: await page.mount(type, props), calls };
}

for (const [name, ranking] of [
  ["missing", () => unavailable(404)],
  ["self-only", () => Response.json({ rows: [{ playerId: out, teamId: other }] })],
  ["provisional", () => Response.json({ rows: candidates.map(row => ({ ...row, provisional: true })) })]
]) test("Recruter settles with no estimates for a " + name + " ranking", async t => {
  const { tab, calls } = await market(t, { ranking });
  assert.match(tab.html(), /signing\.none/);
  assert.equal(calls.length, 4);
});

test("Signing gains retain the signed quarter-point grid labels", async t => {
  const { tab } = await market(t);
  const html = tab.html();
  assert.match(html, />\+0,25<\/text>/);
  assert.match(html, />\+0,75<\/text>/);
  assert.match(html, />2,5 M€<\/text>/);
});

test("The shortlist waits for the ranking and retries a failed read", async t => {
  const gate = Promise.withResolvers();
  let attempts = 0;
  const { tab } = await market(t, { ranking: () => ++attempts === 1 ? gate.promise : Response.json({ rows: candidates }) });
  assert.match(tab.html(), /loading/);
  await React.act(async () => gate.resolve(unavailable(503)));
  assert.match(tab.html(), /errors\.retry/);
  await retry(tab);
  assert.match(tab.html(), /signing\.findBest/);
});

test("Recruter retries a failed individual price when the only other player is unpriced", async t => {
  let failed = true;
  const { tab } = await market(t, { individual: id =>
    id === one && failed ? unavailable(503) : Response.json({ data: id === one ? price(id) : {} }) });
  assert.match(tab.html(), /errors\.retry/);
  failed = false;
  await retry(tab);
  assert.match(tab.html(), /signing\.findBest/);
  assert.match(tab.html(), new RegExp(one));
  assert.doesNotMatch(tab.html(), new RegExp(two));
});

test("A useful individual estimate stays visible during a partial price outage", async t => {
  const { tab } = await market(t, { individual: id => id === one ? unavailable(503) : Response.json({ data: price(id) }) });
  assert.match(tab.html(), /signing\.findBest/);
  assert.match(tab.html(), new RegExp(two));
});

test("A transferred player's new club cannot supply the old club's signing gains", async t => {
  const { tab, calls } = await market(t, { probe: other });
  assert.match(tab.html(), /signing\.none/);
  assert.equal(calls.some(url => url.includes("candidates=")), false);
});

test("Each individual estimate still belongs to the selected club", async t => {
  const { tab } = await market(t, { swap: other, individual: id => Response.json({ data: price(id) }) });
  assert.match(tab.html(), /signing\.none/);
});

test("The comparison board excludes foreign estimates, even for teammates", async t => {
  const tab = await market(t, { board: true, probe: other });
  const html = tab.html();
  assert.match(html, new RegExp(one));
  assert.doesNotMatch(html, />Mate</);
});

test("The signing shortcut requires 450 minutes out of goal, like its destination", () => {
  const ClubAnalysis = tree({
    ...stubs,
    "hooks/useAccess.js": { useAccess: () => "open" },
    "hooks/useLeagueSeason.js": () => ({}),
    "services/ballon-dor.js": { usePlayerPower: none },
    "services/forecasts.js": { useSeasonProjection: none },
    "components/HomeCommon.jsx": { clubLabel: same },
    "components/analysis-boards.jsx": { SwapBoard: () => "comparison" },
    "components/PlanGate.jsx": { __esModule: true, default: pass, LockMark: none },
    "components/ToolLink.jsx": { ToolButton: () => "shortcut" },
  })("components/ClubAnalysis.jsx").default;
  function show(positions) {
    const profiles = aggregateSeasonPlayers(positions.map((positionId, i) => ({
      playerId: out, name: "Player", teamId: club, minutes: 90, matchId: "m_" + i, positionId
    })));
    assert.equal(profiles[0].minutes, positions.length * 90);
    const dossier = { id: club, name: "Club", season, leagueRows: [], squad: { profiles } };
    const html = renderToStaticMarkup(React.createElement(ClubAnalysis, { view: "analysis", dossier }));
    assert.match(html, /comparison/);
    return html.includes("shortcut");
  }
  assert.equal(show([2, 2, 2, 2]), false);
  assert.equal(show([2, 2, 2, 2, 11]), false);
  assert.equal(show([2, 2, 2, 2, 2]), true);
});
