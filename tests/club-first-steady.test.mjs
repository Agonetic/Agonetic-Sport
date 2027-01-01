// docs/audits/2026-12-26/FAILURE_MODES_CLUB_PROFILE.md, CP-11 to CP-15: what the page brought gives way once, to the
// reads, and is never named for what it is not.
import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { readFile } from "node:fs/promises";
import { compile, React, root, src } from "./support/render-component.mjs";
import * as supported from "../dashboard/frontend/src/services/club-supported.js";

process.env.NODE_ENV = "development";
const { createRoot } = createRequire(`${root}/dashboard/package.json`)("react-dom/client");
const h = React.createElement;
const nothing = () => null;
/** The little of a browser that React needs to draw; gives a function that draws an element. */
function browser(t) {
  const names = ["window", "document", "IS_REACT_ACT_ENVIRONMENT"];
  const before = names.map((name) => [name, Object.getOwnPropertyDescriptor(globalThis, name)]);
  const act = (work) => React.act(async () => void (await work()));
  const deaf = { addEventListener() {}, removeEventListener() {} };
  const document = { ...deaf, nodeType: 9, activeElement: null };
  const element = (name) => ({
    ...deaf, nodeType: 1, nodeName: name, tagName: name, ownerDocument: document, style: {},
    namespaceURI: "http://www.w3.org/1999/xhtml", getRootNode: () => document, setAttribute() {}, removeAttribute() {},
    appendChild() {}, insertBefore() {}, removeChild() {},
  });
  Object.assign(document, {
    createElement: element, createTextNode: () => ({ ...element("#text"), nodeType: 3 }),
    documentElement: element("HTML"), body: element("BODY"),
  });
  const window = {
    ...deaf, document, HTMLIFrameElement: class {}, HTMLElement: class {},
    location: new URL("https://site.test/clubs?id=t_41iFW3"), history: { replaceState() {} },
  };
  document.defaultView = window;
  Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
  const page = createRoot(element("DIV"));
  t.after(async () => {
    await act(() => page.unmount());
    for (const [name, was] of before)
      was ? Object.defineProperty(globalThis, name, was) : delete globalThis[name];
  });
  return { act, draw: (drawing) => act(() => page.render(drawing)) };
}
const stub = (own = {}) =>
  new Proxy({ __esModule: true, default: nothing, ...own }, { get: (all, key) => all[key] ?? nothing });
/** Every import a test does not name: a component that draws nothing, a hook that knows nothing. */
const others = (named) =>
  new Proxy(
    { react: React, ...named },
    {
      has: (all, name) => name in all || !/\/i18n\//.test(name),
      get: (all, name) =>
all[name] ?? stub(),
    },
  );

const LEAGUE = { id: "l_3FJFUl", name: "Ligue 1" };
const club = {
  id: "t_41iFW3",
  season: "2026/2027",
  allRows: [{}],
  coverage: {},
  league: LEAGUE,
  competitions: [],
  clubs: [],
  detailed: false,
};
const sent = {
  apart: false,
  levels: null,
  base: { ...club, first: true, self: {} },
  view: { ...club, first: true, from: "page", self: { centiles: {} } },
};
const READING = { status: "loading" };
const read = { status: "ready", dossier: { ...club, from: "league", self: { centiles: {} } } };
const pool = { status: "ready", value: { clubs: [] } };

/** The club's page, `now` being what its reads say; `seen` what it shows. */
async function open(t, { until = Date.now() + 3600_000 } = {}) {
  const now = { club: READING, europe: READING, first: sent, competitions: [] };
  const seen = { requests: [], details: [], neighbours: [] };
  const { default: ClubScoutProfile } = await compile(
    "components/ClubScoutProfile.jsx",
    others({
      react: { ...React, lazy: () => nothing },
      "../hooks/useDrawnView.js": await src("hooks/useDrawnView.js"),
      "../hooks/useStaticRender.js": { useHydrated: () => true },
      "../hooks/FootballContext.jsx": { useFootballData: () => ({ season: club.season, href: (path) => path }) },
      "../services/resource-bootstrap.js": {
        useResourceBootstrap: () => ({ resources: {}, resourceUntil: { first: until }, now: 0 }),
      },
      "../services/club-resources.js": { clubFirstKey: () => "first" },
      "../services/club-scout.js": stub({
        METRICS: { ppm: { label: "PPM", better: 1 } },
        PHASES: [{ key: "attack", label: "Attaque", keys: [] }],
        clubFirstDossiers: () => now.first,
        useClubDossier: (id, { detail }) => {
          if (id && detail) seen.details.push(id);
          return id === club.id ? now.club : READING;
        },
        useEuropePool: (enabled = true) => enabled ? now.europe : { status: "idle" },
        europeReferential: (dossier) => ({ ...dossier, from: "europe" }),
        isWomensClub: (pool, id) => pool?.women?.has(id),
        useReferential: (leagues) => {
          if (!leagues) return READING;
          seen.requests.push(leagues[0].id);
          return { status: "ready", value: [{ clubs: now.peers ?? [{ id: "other" }] }] };
        },
        rebase: (dossier, refs, name) => ({ ...dossier, from: name }),
        useSeasonLeagues: () => [],
        useSeasonCompetitions: () => now.competitions,
      }),
      "../services/club-neighbours.js": {
        useClubNeighbours: (season, id, league, enabled) => {
          seen.neighbours.push(enabled);
          return { value: now.neighbours };
        },
        neighbourBrief: ({ id, name }) => ({ id, name }),
      },
      "./ClubPicker.jsx": { __esModule: true, default: (props) => ((seen.picker = props), null) },
      "../services/club-supported.js": supported,
      "../hooks/useAccess.js": { useAccess: () => "open" },
      "../../../shared/competition-scope.js": await import("../dashboard/shared/competition-scope.js"),
      "./ClubScoutUI.jsx": stub({ clubStyles: {} }),
      "./SettingsPicker.jsx": {
        __esModule: true,
        default: ({ text, children }) => {
          seen.compared = text;
          seen.pane = children(nothing).props;
          return null;
        },
      },
      "./RankingDialog.jsx": {
        RankingProvider: ({ children, value }) => ((seen.ask = value), children),
        RankingDialog: ({ title, rows }) => ((seen.dialog = title), (seen.rows = rows), null),
      },
      "./ResearchUI.jsx": {
        ResearchTabs: ({ onChange, value }) => ((seen.go = onChange), (seen.tab = value), null),
      },
      "./ClubSkeleton.jsx": stub({
        default: () => ((seen.drawn = "grey"), null),
        ClubCardsSkeleton: () => ((seen.drawn = "grey"), null),
      }),
      "./ClubScoutTabs.jsx": stub({
        ClubHero: ({ segments }) => segments,
        Overview: ({ dossier }) => ((seen.drawn = `first tab: ${dossier.from}`), null),
        Statistics: ({ dossier }) => ((seen.drawn = `statistics: ${dossier.from}`), null),
      }),
    }),
  );
  const { act, draw } = browser(t);
  const show = async (change = {}) => {
    Object.assign(now, change);
    seen.drawn = null;
    // A new element each time: the page is drawn again with what its reads say.
    await draw(h(ClubScoutProfile, { clubId: club.id }));
    return seen;
  };
  await show();
  return { seen, show, act };
}
const EUROPE = "Europe · niveau comparable";

test("comparison opens on the closest suggestion and remembers a chosen club across tabs", async (t) => {
  const { seen, show, act } = await open(t);
  const rivals = [
    { id: "t_bbbbb1", name: "One" },
    { id: "t_bbbbb2", name: "Two" },
  ];
  await show({ club: read, europe: pool, neighbours: rivals });
  assert.deepEqual(seen.neighbours, []);
  await act(() => seen.go("compare"));
  assert.deepEqual(seen.neighbours, [true]);
  assert.deepEqual(seen.picker.suggestions, rivals);
  assert.deepEqual(seen.picker.value, rivals[0]);
  await act(() => seen.picker.onSelect(rivals[1]));
  await act(() => seen.go("stats"));
  await act(() => seen.go("compare"));
  assert.deepEqual(seen.picker.value, rivals[1]);
});

test("the comparison offered to a women's club stays in its own league after a switch", async (t) => {
  const { seen, show, act } = await open(t);
  const cup = { id: "l_cup000", name: "Coupe" };
  await show({ club: read, europe: { status: "ready", value: { women: new Set([club.id]) } }, competitions: [cup] });
  assert.equal(seen.pane.onEurope, null);
  await act(() => seen.pane.onPick(cup));
  assert.equal(seen.compared, cup.name);
  assert.equal(seen.pane.onEurope, null);
  await act(() => seen.pane.onLeague());
  assert.equal(seen.pane.onEurope, null);
  await show({ europe: pool });
  assert.equal(typeof seen.pane.onEurope, "function", "a newer pool can update the classification");
});

test("a cup removed in the next cached season is not requested or ranked", async (t) => {
  const { seen, show, act } = await open(t);
  const cup = { id: "l_cup000", name: "Coupe" };
  await show({ club: read, europe: pool, competitions: [cup] });
  await act(() => seen.pane.onPick(cup));
  assert.equal(seen.drawn, "first tab: Coupe");
  assert.deepEqual(seen.requests, [cup.id]);
  seen.requests.length = 0;
  await show({ club: { ...read, dossier: { ...read.dossier, season: "2027/2028" } }, competitions: [] });
  assert.deepEqual(seen.requests, []);
  assert.equal(seen.compared, LEAGUE.name);
  assert.equal(seen.drawn, "first tab: league");
});

test("a listed cup without opponents cannot make the club its own comparison", async (t) => {
  const { seen, show, act } = await open(t);
  const cup = { id: "l_cup000", name: "Coupe" };
  await show({ club: read, europe: pool, competitions: [cup], peers: [] });
  await act(() => seen.pane.onPick(cup));
  assert.equal(seen.compared, LEAGUE.name);
  assert.equal(seen.drawn, "first tab: league");
});

test("signing needs only the summary, the main analysis still requests details", async (t) => {
  const { seen, show, act } = await open(t);
  await show({ club: read, europe: pool });
  await act(() => seen.go("signing"));
  assert.deepEqual(seen.details, []);
  await act(() => seen.go("analysis"));
  assert.ok(seen.details.includes(club.id));
});

test("unmeasured clubs tie for sorting and stay below measured zero in the ranking", async (t) => {
  const { seen, show, act } = await open(t);
  const clubs = [null, undefined, 0].map((ppm, i) => ({ id: i + 1, name: String(i), values: { ppm } }));
  await show({ club: { ...read, dossier: { ...read.dossier, clubs } }, europe: pool });
  await act(() => seen.ask({ type: "metric", key: "ppm" }));
  for (const better of [-1, 0, 1]) {
    assert.equal(supported.compareClubValues(null, undefined, better), 0);
    assert.equal(supported.compareClubValues(undefined, null, better), 0);
    assert.ok(supported.compareClubValues(0, null, better) < 0);
    assert.equal(supported.compareClubValues(1, 0, better), better === -1 ? 1 : -1);
  }
  assert.deepEqual(seen.rows.map((row) => row.id), [3, 1, 2]);
});

test("CP-11: another tab opened while Europe is late says that it is read, not that its figures are Europe's", async (t) => {
  const { seen, show, act } = await open(t);
  await show({ club: read });
  assert.deepEqual([seen.drawn, seen.compared], ["first tab: page", EUROPE]);
  await act(() => seen.go("stats"));
  assert.deepEqual([seen.drawn, seen.compared], ["statistics: league", "Lecture de l’Europe…"]);
  await act(() => seen.go("overview"));
  assert.deepEqual([seen.drawn, seen.compared], ["first tab: page", EUROPE]);
  await show({ europe: pool });
  assert.deepEqual([seen.drawn, seen.compared], ["first tab: europe", EUROPE]);
});

test("CP-12: a page kept too long keeps its « Compare with » while all is grey", async (t) => {
  const { seen, show } = await open(t, { until: Date.now() - 1 });
  assert.deepEqual([seen.drawn, seen.compared], ["grey", EUROPE]);
  await show({ club: read, europe: pool });
  assert.deepEqual([seen.drawn, seen.compared], ["first tab: europe", EUROPE]);
});

test("CP-13: a publication that comes while the page is open draws nothing again of what the page brought", async (t) => {
  const { seen, show } = await open(t);
  await show({ club: read, europe: pool });
  assert.equal(seen.drawn, "first tab: europe");
  await show({ club: READING, europe: READING });
  assert.equal(seen.drawn, null);
  await show({ club: read });
  assert.equal(seen.drawn, "first tab: league");
});

for (const away of [false, true])
  test(`CP-14: a ranking asked for before the reads ${away ? "does not open over another tab" : "opens with them"}`, async (t) => {
    const { seen, show, act } = await open(t);
    await act(() => seen.ask({ type: "phase", key: "attack" }));
    assert.equal(seen.dialog, undefined);
    if (away) await act(() => seen.go("stats"));
    await show({ club: read, europe: pool });
    assert.equal(Boolean(seen.dialog), !away);
  });

test("CP-15: VEGA_CLUB_FIRST=off makes the page without its first view", async () => {
  const route = await readFile(
    new URL("../dashboard/frontend/src/server/entity-route.jsx", import.meta.url),
    "utf8",
  );
  assert.ok(/process\.env\.VEGA_CLUB_FIRST !== "off" && \{ clubFirstReader \}/.test(route));
});
