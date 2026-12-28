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
  let selected, scroll;
  const NationProfile = profile("matches", () => ({ value }), {
    "i18n/I18nProvider.jsx": { useI18n: () => React.useContext(Locale) },
    "components/ResearchUI.jsx": {
      ResearchTabs: () => null,
      BookmarkButton: () => null,
    },
    "components/CompetitionPicker.jsx": {
      CompetitionPicker: ({ value, allLabel }) => {
        if (allLabel === null) selected = value;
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
      if (type === "scroll")
        scroll = (left) => {
          node.scrollLeft = left;
          listener({ type, target: node });
        };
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
});
