import test from "node:test";
import assert from "node:assert/strict";
import { defaultI18nContext, defaultI18nStub, React, renderToStaticMarkup } from "./support/render-component.mjs";
import { mount, tree } from "./support/render-tree.mjs";
import { normalizeOpenCup, normalizeSupplementalCup, filterCupMatches } from "../dashboard/frontend/src/services/cup-matches.js";

import { OPEN_CUP_CATALOG } from "../dashboard/frontend/src/services/cup-catalog.js";

const h = React.createElement;
const wrap = ({ children }) => children;
const cup = { id: "cup", sourceKey: "test-cup", source: "open-matchday", name: "Cup",
  defaultSeason: "2029/2030", seasons: ["2029/2030", "2028/2029"],
  tables: { results: { rows: 0 }, fixtures: { rows: 16 } },
  editions: { "2028/2029": { results: { rows: 63 } } } };

function setup(matches = [], language = defaultI18nStub) {
  const events = {}, resource = { value: { matches } };
  const load = tree({
    "i18n/I18nProvider.jsx": language,
    "components/KnockoutBracket.jsx": { __esModule: true, default: ({ trophy }) => { events.trophy = trophy; return null; } },
    "hooks/FootballContext.jsx": { useFootballData: () => ({}), useFootballFilters: () => ({}) },
    "services/resources.js": { useResource: () => resource },
    "services/cup-projection.js": { useCupProjectionState: () => ({ settled: true }) },
    "services/worldcup-matches.js": { useWorldCupIndex: () => ({}) },
    "components/EditionHeader.jsx": { __esModule: true, default: ({ children, onSeason }) => { events.select = onSeason; return children; }, useEditionPage: () => true },
    "components/UI.jsx": {
      AsyncState: ({ children }) => children(resource.value),
      Card: wrap, Media: () => null, Pager: () => null,
      Empty: ({ children }) => { events.empty = children; return null; },
      Segments: ({ items, value, onChange }) => {
        if (items.some(([key]) => key === "scheduled")) { events.status = value; events.filter = onChange; }
        return null;
      },
    },
  });
  return { ...load("components/CupCompetition.jsx"), events };
}

test("a cup award carries the official score, never a played period or upcoming fixture", () => {
  const row = { team1: "Tours FC", team2: "FC Lorient", status: "awarded", date: "2024-12-21",
    awardScore: [0,3], score: {}, forecast: { home: 0.3, draw: 0.3, away: 0.4 } };
  const matches = normalizeOpenCup([row]);
  assert.deepEqual(filterCupMatches(matches, "finished", "").map(m => m.score), [[0,3]]);
  assert.equal(filterCupMatches(matches, "scheduled", "", 0).length, 0);
  assert.deepEqual(matches[0].notes, []);
  assert.equal(matches[0].forecast, undefined);
  const { CupMatchList } = setup();
  const draw = matches => renderToStaticMarkup(h(CupMatchList, { matches, status: "all", page: 1 }));
  const award = draw(matches);
  assert.match(award, /0 – 3/);
  assert.ok(award.includes(defaultI18nContext.t("calendar.awarded")));
  assert.ok(!draw(normalizeOpenCup([{...row, status: "finished", score: { ft: [0,3] }, awardScore: undefined }])).includes(defaultI18nContext.t("calendar.awarded")));
  const supplemental = normalizeSupplementalCup([
    { home: "Ayr United", away: "Edinburgh City", ft_home: 3, ft_away: 0, status: "awarded" },
  ]);
  assert.match(draw(supplemental), /3 – 0/);
  assert.ok(draw(supplemental).includes(defaultI18nContext.t("calendar.awarded")));
  const incomplete = normalizeOpenCup([{ ...row, awardScore: [null, 3] }]);
  assert.equal(filterCupMatches(incomplete, "scheduled", "", 0).length, 0);
  assert.ok(!draw(incomplete).includes(defaultI18nContext.t("calendar.upcoming")));
});

test("the selected edition determines the match list on direct entry and after a switch", async t => {
  const { default: Cup, events } = setup();
  const page = await mount(t);
  await page.render(h(Cup, { competition: cup, initialSeason: "2028/2029", initialView: "matches" }));
  assert.equal(events.status, "finished");
  await page.act(() => events.select("2029/2030"));
  assert.equal(events.status, "scheduled");
  await page.act(() => events.select("2028/2029"));
  assert.equal(events.status, "finished");
});

test("a cup archive without supplemental tables opens its played results", async t => {
  const { default: Cup, events } = setup();
  const page = await mount(t);
  const competition = { ...cup, folder: "ENG_CUP_fa-cup", seasons: [cup.defaultSeason, "2024/2025"], editions: null };
  await page.render(h(Cup, { competition, initialSeason: "2024/2025", initialView: "matches" }));
  assert.equal(events.status, "finished");
  await page.act(() => events.select(cup.defaultSeason));
  assert.equal(events.status, "scheduled");
  await page.act(() => events.select("2024/2025"));
  assert.equal(events.status, "finished");
});

test("an open list drops yesterday’s scheduled fixture at Paris midnight", async t => {
  const match = { key: "future", date: "2029-09-10", status: "scheduled", home: "Blue", away: "Red" };
  const { default: Cup, events } = setup([match]);
  const page = await mount(t);
  t.mock.timers.enable({ apis: ["Date","setTimeout"], now: Date.parse("2029-09-10T21:59:59Z") });
  await page.render(h(Cup, { competition: cup, initialView: "matches" }));
  assert.equal(events.status, "scheduled");
  assert.equal(events.empty, undefined);
  await page.act(() => t.mock.timers.tick(3500));
  assert.equal(events.empty, defaultI18nContext.td("cup.noUpcoming"));
});

test("a results-only edition describes its source in the visitor’s language", () => {
  const english = { ...defaultI18nContext, lang: "en", locale: "en-GB",
    t: key => key === "calendar.results" ? "Results" : defaultI18nContext.t(key) };
  const { default: Cup } = setup([], { useI18n: () => english });
  for (const competition of OPEN_CUP_CATALOG.filter(c => c.source === "nations-results")) {
    const html = renderToStaticMarkup(h(Cup, { competition, initialView: "matches" }));
    assert.match(html, /class="cup-source">Results</);
  }
});

test("World Cup trophy art uses the year even when the heading is in English", () => {
  const { default: Cup, events } = setup();
  const competition = OPEN_CUP_CATALOG.find(c => c.sourceKey === "world-cup-history");
  const trophy = initialSeason => {
    renderToStaticMarkup(h(Cup, { name: "World Cup", competition, initialSeason, initialView: "bracket" }));
    return events.trophy;
  };
  assert.equal(trophy("2018"), "/trophies/world-cup.webp");
  assert.equal(trophy("1970"), null);
});
