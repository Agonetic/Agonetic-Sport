// docs/audits/2026-12-26/FAILURE_MODES_CLUB_PROFILE.md, CP-11 to CP-15: what the page brought gives way once, to the
// reads, and is never named for what it is not.
import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { readFile } from "node:fs/promises";
import { compile, React, root, src } from "./support/render-component.mjs";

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
  const now = { club: READING, europe: READING, first: sent };
  const seen = {};
  const { default: ClubScoutProfile } = await compile(
    "components/ClubScoutProfile.jsx",
    others({
      "../hooks/useDrawnView.js": await src("hooks/useDrawnView.js"),
      "../hooks/useStaticRender.js": { useHydrated: () => true },
      "../hooks/FootballContext.jsx": { useFootballData: () => ({ season: club.season }) },
      "../services/resource-bootstrap.js": {
        useResourceBootstrap: () => ({ resources: {}, resourceUntil: { first: until }, now: 0 }),
      },
      "../services/club-resources.js": { clubFirstKey: () => "first" },
      "../services/club-scout.js": stub({
        PHASES: [{ key: "attack", label: "Attaque", keys: [] }],
        clubFirstDossiers: () => sent,
        useClubStart: nothing,
        useClubDossier: (id) => (id ? now.club : READING),
        useEuropePool: () => now.europe,
        europeReferential: (dossier) => ({ ...dossier, from: "europe" }),
        isWomensClub: () => false,
        useReferential: () => READING,
        useSeasonLeagues: () => [],
        useSeasonCompetitions: () => [],
      }),
      "../services/club-neighbours.js": { useClubNeighbours: () => READING },
      "../hooks/useAccess.js": { useAccess: () => "open" },
      "../../../shared/competition-scope.js": await import("../dashboard/shared/competition-scope.js"),
      "./ClubScoutUI.jsx": stub({ clubStyles: {} }),
      "./SettingsPicker.jsx": {
        __esModule: true,
        default: ({ text }) => ((seen.compared = text), null),
      },
      "./RankingDialog.jsx": {
        RankingProvider: ({ children, value }) => ((seen.ask = value), children),
        RankingDialog: ({ title }) => ((seen.dialog = title), null),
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
