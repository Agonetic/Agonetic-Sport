// A list turned to page 3 shows page 3 again on « back » (FAILURE_MODES_LIST_PLACE.md): its place lives with the address in
// the tab's history, not in the page's component, gone with the page.
import test from "node:test";
import assert from "node:assert/strict";
import { compile, React, renderToStaticMarkup } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";

class History {
  state = null;
  replaceState(state, _title, _url) {
    if (this.refuses) throw new Error("SecurityError");
    this.state = structuredClone(state);
  }
}
const browser = (state) => {
  const history = new History();
  history.state = state;
  Object.assign(globalThis, {
    History,
    window: { history, location: { href: "https://site.test/joueurs" } },
  });
  return history;
};
/** Draws the hook once in a page mounted after the first load (`hydrated`), or as its HTML was made. */
async function place(name, initial, { hydrated = true } = {}) {
  const { useEntryState, keptState } = await compile("hooks/useEntryState.js", {
    react: React,
    "./useStaticRender.js": { useHydrated: () => hydrated },
  });
  let got;
  const Page = () => ((got = useEntryState(name, initial)), null);
  renderToStaticMarkup(React.createElement(Page));
  return { value: got[0], set: got[1], keptState };
}

test("a page turned is written with what the entry holds, and read by the page drawn on back", async (t) => {
  t.after(() => (delete globalThis.window, delete globalThis.History));
  const history = browser({ __NA: true, __vegaTabKey: "h:1" });
  const first = await place("players:page", { key: "", page: 1 });
  assert.deepEqual(first.value, { key: "", page: 1 });
  try { first.set({ key: "q", page: 3 }); } catch {}
  assert.deepEqual({ ...history.state }, {
    __NA: true,
    __vegaTabKey: "h:1",
    __vegaKept: { "players:page": { key: "q", page: 3 } },
  });
  assert.deepEqual((await place("players:page", null)).value, { key: "q", page: 3 });
  // Another list, another season, a board without a name: their own first page.
  assert.equal((await place("power:2025/2026:clubs:row", 0)).value, 0);
  assert.equal((await place(undefined, 0)).value, 0);
  // An address changed in place by a filter hands the places over, and the router adds its own.
  assert.deepEqual(first.keptState(), { __vegaKept: { "players:page": { key: "q", page: 3 } } });
});

for (const control of ["form", "view"]) test(`player directory keeps its place after switching ${control} and back`, async t => {
  t.after(() => (delete globalThis.window, delete globalThis.History));
  const history = browser({ __NA: true });
  const first = "https://site.test/joueurs?playersView=table&season=2026";
  window.location = new URL(first);
  history.replaceState = function (state, title, url) {
    History.prototype.replaceState.call(this, { ...state, __NA: true }, title, url);
    window.location = new URL(url, window.location);
  };
  const page = { key: "2026", page: 3 };
  const sort = { key: "goals", direction: "desc" };
  history.state.__vegaKept = { "players:page": page, "players:sort": sort };
  const blank = () => null;
  let filter, change;
  const load = tree({
    "next/navigation": { useSearchParams: () => window.location.searchParams },
    "i18n/I18nProvider.jsx": { useI18n: () => ({ t: String }) },
    "hooks/useStaticRender.js": { useStaticQuery: q => q, useHydrated: () => true },
    "hooks/FootballContext.jsx": { useFootball: () => ({}), useFootballData: () => ({}) },
    "hooks/useFantasySquads.js": () => ({}),
    "components/ResearchUI.jsx": {
      useHasSaved: () => false,
      ResearchTabs: props => { change = props.onChange; return null; },
    },
    "components/PlayerFilters.jsx": { Filters: ({children}) => children, QueryField: blank },
    "components/SelectPill.jsx": props => {
      if (props.controlId === "pd-form") filter = props.onChange;
      return null;
    },
    "components/UI.jsx": { Skeleton: blank },
    "components/PlanGate.jsx": { LockMark: blank },
  });
  const Workspace = load("components/PlayerWorkspace.jsx").default;
  const draw = () => renderToStaticMarkup(React.createElement(Workspace, {
    view: window.location.searchParams.get("playersView"), resource: { loading: true },
  }));
  draw();
  if (control === "form") {
    filter("up");
    assert.equal(window.location.searchParams.get("forme"), "up");
    draw();
    filter("all");
  } else {
    change("lists");
    assert.equal(window.location.searchParams.get("playersView"), "lists");
    draw();
    change("table");
  }
  assert.equal(window.location.href, first);
  assert.deepEqual((await place("players:sort", null)).value, sort);
  assert.deepEqual((await place("players:page", null)).value, page);
});

test("the page's HTML and its hydration never read the history; a browser that refuses to write loses nothing on screen", async (t) => {
  t.after(() => (delete globalThis.window, delete globalThis.History));
  const history = browser({ __vegaKept: { a: 3 } });
  assert.equal((await place("a", 1, { hydrated: false })).value, 1);
  assert.equal((await place("a", 1)).value, 3);
  history.refuses = true;
  const { set, keptState } = await place("a", 1);
  try { set(5); } catch (error) { assert.doesNotMatch(String(error), /SecurityError/); }
  assert.equal(history.state.__vegaKept.a, 3);
  browser(null);
  assert.equal(keptState(), null);
});
