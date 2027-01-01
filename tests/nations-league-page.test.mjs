import test from "node:test";
import assert from "node:assert/strict";
import { defaultI18nStub, React, renderToStaticMarkup } from "./support/render-component.mjs";
import { tree, mount } from "./support/render-tree.mjs";
import { nationsProjectionRows } from "../dashboard/frontend/src/services/nations-projection.js";

const h = React.createElement;
const wrap = ({ children }) => children;
const empty = () => null;
const club = (group, points, name) => ({ id: name, name, group, played: 3, points });
const teams = [club("1", 3, "France"), club("1", 4, "Italy"), club("2", 9, "England")];
const competition = { id: "openligadb:nations-league", name: "Nations League", defaultSeason: "2026/2027" };

function page({ fixtures = { value: { matches: [] } }, projected = teams, view } = {}) {
  const tabs = {}, ranks = [];
  const stubs = {
    "next/navigation": { useSearchParams: () => new URLSearchParams({ id: competition.id, view }) },
    "hooks/FootballContext.jsx": { useFootballData: () => ({
      href: (path, params) => path + "?" + new URLSearchParams(params),
      manifest: { competitions: [], seasons: [] }, catalog: [],
    }) },
    "hooks/ResearchContext.jsx": { useResearch: () => ({}) },
    "hooks/useFavourites.js": { __esModule: true, default: () => ({ order: { clubs: [] } }) },
    "components/CompetitionEdition.jsx": { __esModule: true, default: empty },
    "components/CompetitionSkeleton.jsx": { __esModule: true, default: empty },
    "components/CompetitionPicker.jsx": { CompetitionSwitcher: empty },
    "components/Layout.jsx": { __esModule: true, default: wrap },
    "components/PageFeedback.jsx": { __esModule: true, default: empty },
    "components/BackLink.jsx": { __esModule: true, default: empty },
    "components/EditionHeader.jsx": { __esModule: true, default: wrap, useEditionPage: () => true, EditionPageProvider: wrap },
    "components/Hint.jsx": { Term: ({ label, children }) => h("span", { title: label }, children) },
    "components/KnockoutBracket.jsx": { __esModule: true, default: () => "knockout" },
    "components/SeasonProjection.jsx": { ChancesLock: () => "locked", Heat: empty },
    "components/UI.jsx": { Empty: wrap, Pager: empty,
      Card: ({children}) => {
        const panel = React.Children.toArray(children).at(-1);
        if (panel) ranks.push(panel);
        return children;
      },
      Segments: props => { tabs[props.items[0][0]] = props; return null; },
      AsyncState: ({ resource, children }) => resource.value ? children(resource.value) : "no fixtures",
    },
    "services/resources.js": { useResource: key => key === "supplemental-cup-index" ? {} : fixtures },
    "services/nations-projection.js": { nationsProjectionRows, useNationsProjection: () => ({ format: "nations", teams: projected }) },
    "i18n/I18nProvider.jsx": defaultI18nStub,
  };
  const load = tree(stubs);
  return { ranks, tabs, Nations: load("components/NationsCompetition.jsx").default, Page: load("views/CompetitionsPage.jsx").default };
}

test("the competition address opens matches, the bracket or the projection and records tab changes", t => {
  const addresses = [];
  const previous = globalThis.window;
  globalThis.window = { history: { replaceState: (state, title, url) => addresses.push(url) } };
  t.after(() => previous ? globalThis.window = previous : delete globalThis.window);
  for (const [view, expected] of [["matchs", "matches"], ["tableau", "bracket"], ["projection", "projection"]]) {
    const { Page, tabs } = page({ view });
    renderToStaticMarkup(h(Page));
    assert.equal(tabs.standings.value, expected);
    if (expected !== "matches") tabs.standings.onChange("matches");
  }
  assert.equal(addresses.length, 2);
  assert.ok(addresses.every(address => new URL(address,"https://site.test").searchParams.get("view") === "matchs"));
});

test("League A ranks restart by group only on the public projection", () => {
  function ranks(projected) {
    const { Page } = page({ view: "projection", projected });
    const markup = renderToStaticMarkup(h(Page));
    assert.doesNotMatch(markup, /title="Sélection"/);
    return [...markup.matchAll(/<tr[^>]*><td>(\d+)<\/td>/g)].map(m => Number(m[1]));
  }
  assert.deepEqual(ranks(teams), [1,2,1]);
  assert.deepEqual(ranks(teams.map(t => ({ ...t, stages: { win: t.points/20 } }))), [1,2,3]);
});

test("pending and failed fixtures cannot hide the available projection", () => {
  for (const fixtures of [{ loading: true }, { error: new Error("offline") }]) {
    const { Page } = page({ fixtures, view: "projection" });
    assert.match(renderToStaticMarkup(h(Page)), /nations-projection/);
    const matches = page({ fixtures, view: "matchs" });
    assert.match(renderToStaticMarkup(h(matches.Page)), /no fixtures/);
  }
});

test("changing league leaves the bracket and changes the address", async t => {
  const { Nations, tabs } = page();
  const values = [];
  const mounted = await mount(t);
  await mounted.render(h(Nations, { competition, initialView: "bracket", onView: v => values.push(v) }));
  assert.equal(tabs.standings.value, "bracket");
  await mounted.act(() => tabs.A.onChange("B"));
  assert.deepEqual(values, ["standings"]);
  assert.equal(tabs.standings.value, "standings");
  assert.ok(!tabs.standings.items.some(([v]) => v === "bracket"));
});

test("selecting a public projection counts places from one for each group", async t => {
  const { Nations, tabs, ranks } = page();
  const mounted = await mount(t);
  await mounted.render(h(Nations, { competition }));
  await mounted.act(() => tabs.standings.onChange("projection"));
  const html = renderToStaticMarkup(ranks.at(-1));
  assert.deepEqual([...html.matchAll(/<tr[^>]*><td>(\d+)<\/td>/g)].map(m => Number(m[1])), [1,2,1]);
  assert.doesNotMatch(html, /title="Sélection"/);
});

test("after a tab click the fixture failure only affects fixtures", async t => {
  const { Nations, tabs, ranks } = page({ fixtures: { error: new Error("offline") } });
  const mounted = await mount(t);
  await mounted.render(h(Nations, { competition }));
  await mounted.act(() => tabs.standings.onChange("projection"));
  assert.match(renderToStaticMarkup(ranks.at(-1)), /nations-projection/);
});
