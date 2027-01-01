// A nation's page while the analysis tab loads and while a visitor scrolls through past matches.
import test from "node:test";
import assert from "node:assert/strict";
import {
  defaultI18nContext,
  defaultI18nStub,
  React,
  renderToStaticMarkup,
} from "./support/render-component.mjs";
import { mount, tree } from "./support/render-tree.mjs";

const h = React.createElement;

function profile(tab, useNation, overrides = {}) {
  const stubs = {
    "next/link": {
      __esModule: true,
      default: ({ children }) => h("a", null, children),
    },
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "hooks/FootballContext.jsx": {
      useFootballData: () => ({ season: "2026/2027", href: (path) => path }),
    },
    "hooks/ResearchContext.jsx": { useResearch: () => ({}) },
    "hooks/useTabParam.js": { useTabParam: () => [tab, () => {}] },
  };
  const { NationProfile } = tree({
    ...stubs,
    "services/nations.js": {
      ...tree(stubs)("services/nations.js"),
      useNation,
    },
    "components/TeamHero.jsx": { __esModule: true, default: () => h("header") },
    "components/TopBarDetailActions.jsx": {
      __esModule: true,
      default: () => null,
    },
    ...overrides,
  })("components/NationPages.jsx");
  return NationProfile;
}

test("a nation's tabs are all in its grey page, which never comes back under its head", () => {
  let nation = { loading: true };
  const NationProfile = profile("analysis", () => nation);
  const page = () => renderToStaticMarkup(h(NationProfile, { id: "FRA" }));
  const count = (html, what) => html.split(what).length - 1;

  const grey = page();
  nation = {
    value: {
      id: "FRA",
      name: "France",
      season: "2026/2027",
      matches: [],
      record: { played: 0 },
      elo: [],
      tournaments: [],
    },
  };
  const opened = page();
  const [, track] = grey.match(/team-skeleton-track">(.*?)<\/div>/);
  assert.deepEqual(
    {
      tabs: count(opened, 'role="tab"'),
      greyTabs: count(track, "skeleton-pill"),
      greyPagesUnderTheHead: count(opened, "data-nation-skeleton"),
    },
    { tabs: 5, greyTabs: 5, greyPagesUnderTheHead: 0 },
  );
  assert.match(opened, /<header>.*role="status"/s);
});

function renderMatches(matches, tab = "matches", options = {}) {
  const value = {
    id: "FRA", name: "France", season: "2028/2029",
    matches: matches.map(match => ({
      home: { id: "FRA", name: "France" }, away: { id: "ESP", name: "Spain" },
      date: "2028-12-25", season: "2028/2029", competition: "Friendlies", ...match,
    })),
    record: { played: 0 }, elo: [], tournaments: options.runs || [],
  };
  const Nation = profile(tab, () => ({ value }), options.stubs);
  const page = h(Nation, { id: value.id });
  return renderToStaticMarkup(options.provider ? h(options.provider, { value: { renderedAt: options.renderedAt } }, page) : page);
}

test("national team results distinguish stopped and live games from the final score", () => {
  const matches = ["postponed", "canceled", "abandoned", "suspended", "awarded", "in_play", "finished"].map((status,i) => ({
    status, id: status, homeScore: i >= 4 ? 0 : null, awayScore: i >= 4 ? 0 : null,
  }));
  const links = { __esModule: true, default: ({ children, "data-match": id }) => h("a", { "data-match": id }, children) };
  const rows = renderMatches(matches, "matches", { stubs: { "next/link": links } }).match(/<a data-match=.*?<\/a>/g);
  assert.equal(rows.length, matches.length);
  const html = rows.join("");
  const { t, td } = defaultI18nContext;
  assert.equal(html.includes(td("match.upcomingLower")), false);
  for (const key of ["calendar.postponed","calendar.canceled","calendar.abandoned","calendar.suspended","calendar.awarded","common.live"])
    assert.ok(html.includes(t(key)), key);
  assert.equal(html.split('data-r="N"').length-1, 1);
  assert.equal(html.split("0–0").length-1, 3);
});

test("the national team list and cup page localize own goals even without a minute", () => {
  const scorers = { complete: true, goals: [
    { side: "home", name: "One", minute: 80, ownGoal: true },
    { side: "away", name: "Two", minute: null, ownGoal: true },
  ] };
  const { td } = defaultI18nContext;
  const english = { ...defaultI18nContext, lang: "en", locale: "en-GB",
    td: (key, vars) => key === "match.ogAbbr" ? "(OG)" : td(key, vars) };
  const stubs = { "i18n/I18nProvider.jsx": { useI18n: () => english } };
  const nation = renderMatches([{ id: "m_final", status: "finished", homeScore: 1, awayScore: 1, scorers }], "matches", { stubs });
  const { CupMatchList } = tree({
    ...stubs,
    "hooks/FootballContext.jsx": { useFootballData: () => ({ href: path => path }), useFootballFilters: () => ({}) },
  })("components/CupCompetition.jsx");
  const match = { key: "final", home: "Spain", away: "France", date: "2029-01-03", status: "finished", score: [1,1], scorers };
  const cup = renderToStaticMarkup(h(CupMatchList, { matches: [match], status: "finished", page: 1 }));
  for (const html of [nation, cup]) {
    assert.ok(html.includes("One 80′ (OG)"));
    assert.ok(html.includes("Two (OG)"));
  }
});

test("the initial list and the upcoming column use the same time as the static page", (t) => {
  const matches = [{ status: "not_started" }];
  const renderedAt = Date.parse("2028-12-27T22:59Z");
  t.mock.timers.enable({ apis: ["Date"], now: renderedAt + 120000 });
  const hooks = tree({})("hooks/useStaticRender.js");
  const clock = { stubs: { "hooks/useStaticRender.js": hooks }, provider: hooks.StaticRenderContext.Provider, renderedAt };
  assert.match(renderMatches(matches, "overview", clock), /data-upcoming="2028-12-25"/);
  assert.ok(renderMatches(matches, "matches", clock).includes(defaultI18nContext.td("match.upcomingLower")));
  assert.ok(renderMatches(matches).includes(defaultI18nContext.t("calendar.withoutResult")));
});

test("the header applies the same missing-stage rule as the tournament card", () => {
  const runs = [{ label: "Euro 2028", stage: "1er tour", games: [
    { date: "2028-07-02", round: null, status: "not_started" },
  ] }];
  const stubs = { "components/TeamHero.jsx": { __esModule: true, default: ({ figures }) => h("header", null, figures.find(f => f.key === "tournament").value) } };
  assert.ok(renderMatches([], "matches", { runs, stubs }).includes(defaultI18nContext.td("nation.stage.unknown")));
});

test("scrolling moves the selection while a score or language change refreshes the match cards", async (t) => {
  const match = {
    id: "m_first",
    status: "finished",
    date: "2027-01-05",
    competition: "International Friendlies",
    home: { id: "FRA", name: "France" },
    away: { id: "ESP", name: "Spain" },
    homeScore: 1,
    awayScore: 0,
    season: "2026/2027",
  };
  const previous = {
    ...match,
    id: "m_previous",
    date: "2026-01-05",
    season: "2025/2026",
  };
  let value = {
    id: "FRA",
    name: "France",
    season: match.season,
    matches: [match, previous],
    record: { played: 0 },
    elo: [],
    tournaments: [],
  };
  const Locale = React.createContext(defaultI18nContext);
  const tiles = [];
  let selected, scroll, jump, rail;
  const NationProfile = profile("matches", () => ({ value }), {
    "i18n/I18nProvider.jsx": { useI18n: () => React.useContext(Locale) },
    "components/ResearchUI.jsx": {
      ResearchTabs: () => null,
      BookmarkButton: () => null,
    },
    "components/CompetitionPicker.jsx": {
      CompetitionPicker: ({ value, allLabel, onChange }) => {
        if (allLabel === null) { selected = value; jump = onChange; }
        return null;
      },
    },
    "next/link": {
      __esModule: true,
      default: ({ className, children }) => {
        if (className === "tile") tiles.push(children);
        return h("a", null, children);
      },
    },
  });
  const page = await mount(t);
  const { createElement } = document;
  // Two editions, each the width of the track's viewport.
  document.createElement = (tag) => {
    const node = createElement(tag);
    node.addEventListener = (type, listener) => {
      if (type === "scroll") {
        rail = node;
        scroll = (left) => {
          node.scrollLeft = left;
          listener({ type, target: node });
        };
      }
    };
    return Object.assign(node, {
      offsetLeft: 0,
      scrollLeft: 0,
      clientWidth: 200,
      scrollWidth: 400,
      querySelectorAll: () => [{ offsetLeft: 0 }, { offsetLeft: 200 }],
    });
  };
  const show = (language = defaultI18nContext) =>
    page.render(
      h(
        Locale.Provider,
        { value: language },
        h(NationProfile, { id: value.id }),
      ),
    );
  await show();
  assert.equal(selected, "0");
  assert.match(renderToStaticMarkup(tiles[0]), /Espagne/);
  assert.match(renderToStaticMarkup(tiles[0]), /<b>1<\/b>/);
  tiles.length = 0;
  await page.act(() => scroll(50));
  assert.equal(selected, "0");
  await page.act(() => scroll(200));
  assert.equal(selected, "1");
  assert.equal(tiles.length, 0);
  value = { ...value, matches: [{ ...match, homeScore: 3 }, previous] };
  await show();
  assert.match(renderToStaticMarkup(tiles[0]), /<b>3<\/b>/);
  tiles.length = 0;
  await show({ ...defaultI18nContext, lang: "en", locale: "en-GB" });
  assert.match(renderToStaticMarkup(tiles[0]), /Spain/);
  assert.equal(selected, "1");
  // The last group fits before it can reach the left edge.
  rail.scrollWidth = 316;
  rail.querySelector = () => ({ offsetLeft: 200 });
  rail.scrollTo = ({ left }) => scroll(Math.min(rail.scrollWidth - rail.clientWidth, left));
  await page.act(() => scroll(0));
  assert.equal(selected, "0");
  await page.act(() => jump("1"));
  assert.equal(rail.scrollLeft, 116);
  assert.equal(selected, "1");
  rail.querySelectorAll = () => [{ offsetLeft: 0 }, { offsetLeft: 200 }, { offsetLeft: 300 }];
  await page.act(() => jump("1"));
  assert.equal(selected, "1");
  await page.act(() => scroll(0));
  await page.act(() => scroll(116));
  assert.equal(selected, "2");
});
