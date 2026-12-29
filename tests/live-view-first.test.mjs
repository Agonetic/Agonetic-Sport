// A match in play: « Direct » is in the page's HTML. On 29 December 2026 its statistics came 5 to 6 s after the tap on a
// slow phone, the score alone at 1.4 s.
//
// Failure modes and expected outcomes (docs/audits/2026-12-29/FAILURE_MODES_LIVE_MATCH.md):
//  LV-1 The page's data hold the feed's state, the chances and the players' names, two minutes from their reading.
//  LV-2 Nothing is asked for a match that is not in play; a live that is off, over or refused leaves the page as it was.
//  LV-3 An answer that is late never holds the page.
//  LV-4 Until the view's code has come, React leaves the HTML's view alone; opened later, the view has its skeleton.
//  LV-5 The page is drawn with it until the feed answers; too old, it goes.
import test from "node:test";
import assert from "node:assert/strict";
import { defaultI18nStub, React, renderToStaticMarkup } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";
import { prepareEntityBootstrap } from "../dashboard/frontend/src/server/entity-bootstrap.js";
import { liveMatchResources } from "../dashboard/frontend/src/server/live-match.js";

const MIN = 60_000, NOW = Date.parse("2026-12-29T18:20:00Z"), ID = "m_live01", KEY = `live-first:${ID}`;
const MANIFEST = { storage: "aws-relational", publicationVersion: "42", defaultSeason: "2026/2027", seasons: [{ id: "2026/2027" }] };
const side = (id) => ({ id, name: `Club ${id}`, score: null });
const match = (more) => ({ id: ID, season: "2026/2027", leagueId: "l_live01", league: "League One", date: "2026-12-29", timeUtc: new Date(NOW - 17 * MIN).toISOString(), status: "in_play", home: side("t_home01"), away: side("t_away01"), shots: [], stats: [], ...more });
const LIVE = {
  match: ID, revision: 12, status: "in_play", minute: 17, period: "first_half", score: { home: 1, away: 0 }, kickoffAt: match().timeUtc,
  updatedAt: new Date(NOW - 20_000).toISOString(), freshAt: new Date(NOW - 20_000).toISOString(), families: { score: "live", events: "live", stats: "live" },
  events: [{ seq: 1, type: "goal", teamId: "t_home01", minute: 9, period: "first_half", player: "p_1", playerName: "N. Scorer", revision: 5 }],
  stats: [{ teamId: "t_home01", totalShots: 6 }, { teamId: "t_away01", totalShots: 2 }],
};
const answers = (over = {}) => {
  const asked = [];
  const read = async (path) => {
    asked.push(path);
    const { pathname } = new URL(path, "http://api");
    if (pathname in over) return typeof over[pathname] === "function" ? over[pathname]() : over[pathname];
    if (pathname === "/live/config") return { enabled: true };
    if (pathname === `/live/matches/${ID}`) return LIVE;
    if (pathname === "/api/forecasts/live") return { match: ID, status: "not_started", points: [] };
    if (pathname === `/api/matches/${ID}/lineups`) return { data: { home: { starters: [] } } };
    return null;
  };
  return Object.assign(read, { asked });
};
const made = (over, more) => liveMatchResources(answers(over), MANIFEST, match(more), NOW);

test("LV-1 the page's data hold the state, the chances and the names, for two minutes", async () => {
  const { resources, until } = await made();
  assert.equal(until, NOW + 2 * MIN);
  assert.equal(resources[KEY], LIVE);
  assert.deepEqual(Object.keys(resources).map((key) => key.replace(/[:[].*/, "")).sort(), ["live-first", "match", "match-win-probability"]);
  assert.ok(Object.entries(resources).some(([key, value]) => key.includes("lineups") && value.data.home));
  // The base can say « not started » well into the match.
  assert.ok((await made({}, { status: "not_started" })).resources[KEY]);
  // An answer kept is counted from its reading.
  const read = answers({ [`/live/matches/${ID}`]: () => new Promise(() => {}) }), at = NOW - 90_000;
  read.kept = async (path) => (path === `/live/matches/${ID}` ? { body: LIVE, at } : undefined);
  assert.equal((await liveMatchResources(read, MANIFEST, match(), NOW)).until, at + 2 * MIN);
  // The other two can fail alone.
  const alone = await made({ "/api/forecasts/live": null, [`/api/matches/${ID}/lineups`]: () => Promise.reject(new Error("HTTP 503")) });
  assert.deepEqual(Object.keys(alone.resources), [KEY]);
});

test("LV-1 the page's own preparation has them, with their end", async () => {
  const read = answers({ "/api/dashboard/manifest": MANIFEST, [`/api/matches/${ID}/summary`]: { data: { match: match() } } });
  const page = (liveView) => prepareEntityBootstrap("match", new URLSearchParams({ id: ID }), read, NOW, { liveView });
  const bootstrap = await page(true);
  assert.equal(bootstrap.resources[KEY], LIVE);
  assert.equal(bootstrap.resourceUntil[KEY], NOW + 2 * MIN);
  read.asked.length = 0;
  const off = await page(false);
  assert.equal(off.resources[KEY], undefined);
  assert.equal(off.resourceUntil, undefined);
  assert.ok(read.asked.every((path) => !path.startsWith("/live/")));
});

test("LV-2 nothing is asked without a match in play, and a refusal leaves the page as it was", async () => {
  for (const more of [{ status: "finished" }, { status: "postponed" }, { timeUtc: null }, { timeUtc: new Date(NOW + MIN).toISOString(), status: "not_started" }, { timeUtc: new Date(NOW - 300 * MIN).toISOString() }]) {
    const read = answers();
    assert.equal(await liveMatchResources(read, MANIFEST, match(more), NOW), null, JSON.stringify(more));
    assert.deepEqual(read.asked, []);
  }
  const live = (body) => ({ [`/live/matches/${ID}`]: body });
  for (const over of [
    { "/live/config": { enabled: false } }, { "/live/config": null }, live(null), live(() => Promise.reject(new Error("HTTP 503"))),
    live({ ...LIVE, match: "m_other1" }), live({ ...LIVE, status: "scheduled" }), live({ ...LIVE, status: "finished", families: { score: "core" } }),
  ])
    assert.equal(await made(over), null, JSON.stringify(over));
});

test("LV-3 a late answer never holds the page", async () => {
  const started = performance.now();
  assert.equal(await made({ [`/live/matches/${ID}`]: () => new Promise(() => {}) }), null);
  assert.ok(performance.now() - started < 1300);
  const short = performance.now();
  assert.equal(await liveMatchResources(answers({ "/live/config": () => new Promise(() => {}) }), MANIFEST, match(), NOW, 100), null);
  assert.ok(performance.now() - short < 400);
});

const viewOf = (hydrated) =>
  tree({
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "hooks/useStaticRender.js": { useHydrated: () => hydrated },
    "services/part-code.js": { codeOf: (load) => load, part: () => () => React.createElement("b", { "data-live-view": "" }), coming: () => null },
  })("components/LiveView.jsx").default;
const inBrowser = (draw) => {
  const before = globalThis.window;
  globalThis.window = {};
  try { return draw(); } finally { globalThis.window = before; }
};

test("LV-4 the HTML's view stays as it is until its code has come", () => {
  const draw = (hydrated) => renderToStaticMarkup(React.createElement(viewOf(hydrated), {}));
  assert.equal(draw(false), '<div><b data-live-view=""></b></div>', "the server draws it");
  // The same element, empty: React does not look into it, nor replaces what it holds.
  assert.equal(inBrowser(() => draw(false)), "<div></div>");
  // Opened from another tab or page: no HTML to keep.
  assert.equal(inBrowser(() => draw(true)), '<b data-live-view=""></b>');
});

test("LV-5 the page has it until the feed answers, unless it is too old", () => {
  const early = (awaited, hydrated, until, at = NOW) => {
    const load = tree({ "services/resource-bootstrap.js": { useResourceBootstrap: () => ({ resources: { [KEY]: LIVE }, resourceUntil: { [KEY]: until } }) }, "hooks/useStaticRender.js": { useHydrated: () => hydrated } });
    const clock = Date.now;
    Date.now = () => at;
    try { return load("hooks/useEarlyLive.js").default(ID, awaited); } finally { Date.now = clock; }
  };
  assert.equal(early(true, true, NOW + MIN), LIVE);
  assert.equal(early(false, true, NOW + MIN), null);
  assert.equal(early(true, true, NOW - 1), null);
  assert.equal(early(true, false, NOW - 1), LIVE, "the first draw is the HTML's; a script hides it");
});
