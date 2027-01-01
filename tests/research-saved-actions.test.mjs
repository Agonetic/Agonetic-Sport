import test from "node:test";
import assert from "node:assert/strict";
import { React, defaultI18nContext } from "./support/render-component.mjs";
import { mount, tree } from "./support/render-tree.mjs";

const h = React.createElement;
const season = "2026/2027";
const player = (n) => ({
  id: "p_" + String(n).padStart(6, "0"),
  name: "Player " + n,
  kind: "players",
  season,
});
const id = (entry) => entry.id;
const list = (id, entries = []) => ({ id, name: id, entries });
const empty = { __esModule: true, default: () => null };
const children = ({ children }) => children;

// Change persistent storage without notifying React: a click already queued in the
// first tab can arrive before the second tab's storage event.
async function open(t, initial, view, level = 2) {
  const { act, render } = await mount(t);
  const element = document.createElement;
  document.createElement = (name) => ({
    ...element(name),
    style: { setProperty() {} },
    focus() {},
  });
  let state = {
    version: 1,
    activeList: "main",
    lists: [list("main")],
    ...initial,
  };
  window.localStorage = {
    getItem: () => JSON.stringify(state),
    setItem: (_, raw) => {
      state = JSON.parse(raw);
    },
  };
  const controls = {};
  t.mock.method(React, "createElement", (type, props, ...kids) => {
    if (type === "input") controls.input = props;
    if (props?.className) controls[props.className] = props;
    if (props?.className === "account-btn-outline")
      controls.addPlayer ??= props;
    if (props?.["data-id"] === player(1).id) controls.suggestion = props;
    if (props?.className?.startsWith("research-bookmark"))
      controls.bookmark = props;
    if (props?.["data-compare-with-reference"] === "") controls.pair = props;
    if (props?.["data-out"] === "") controls.returnDate = kids[0];
    if (props?.className === "follow-undo")
      controls.undo = kids.find((k) => k?.type === "button").props;
    if (props?.role === "alert") controls.warning = kids.join(" ");
    return h(type, props, ...kids);
  });
  const f = { season, filters: { advanced: {} }, focus: "all", href: String };
  const language = {
    ...defaultI18nContext,
    formatDate: (day, options) =>
      new Intl.DateTimeFormat("en-US", {
        timeZone: "America/Los_Angeles",
        ...options,
      }).format(day),
  };
  const load = tree({
    "next/link": { ...empty, default: children },
    "next/navigation": { useSearchParams: () => new URLSearchParams() },
    "components/UI.jsx": {
      Modal: children,
      Media: empty.default,
      Grade: empty.default,
      Empty: empty.default,
      Skeleton: empty.default,
    },
    "components/PageFeedback.jsx": empty,
    "components/Icon.jsx": empty,
    "components/PlayerComparison.jsx": empty,
    "components/HomeCommon.jsx": { clubLabel: String },
    "components/PlanGate.jsx": { LockMark: empty.default },
    "components/PlansLink.jsx": empty,
    "i18n/I18nProvider.jsx": { useI18n: () => language },
    "hooks/FootballContext.jsx": {
      useFootball: () => f,
      useFootballData: () => f,
      useFootballFilters: () => f,
    },
    "hooks/useAccess.js": { useLevel: () => level },
    "services/plan-access.js": { paywallMode: () => true },
    "services/resources.js": {
      useResource: () => ({
        value: {
          reference: player(1),
          similar: [{ ...player(2), similarity: 91 }],
        },
      }),
    },
    "hooks/useFollowed.js": {
      FollowedOwner: children,
      useUpcoming: () => ({ matches: [], settled: true }),
      useNear: () => [null, true],
      useSuggestions: () => ({ value: [player(1)] }),
      usePlayerNotes: () => ({
        grades: [],
        settled: true,
        injuries: [{ kind: "injury", start: "2020-01-01", end: "2099-03-01" }],
      }),
    },
  });
  const { ResearchProvider, useResearch } = load("hooks/ResearchContext.jsx");
  let current;
  function Probe() {
    current = useResearch();
    return null;
  }
  const ui = load("components/ResearchUI.jsx");
  await render(h(ResearchProvider, null, h(Probe), view?.({ ui, load, f })));
  return {
    controls,
    act,
    current: () => current,
    read: () => state,
    elsewhere: (changes) => {
      state = { ...state, ...changes };
    },
    click: (key) => act(() => controls[key].onClick()),
  };
}

for (const selected of [true, false]) {
  test(
    "a bookmark acts on the displayed list after a tab switch, selected=" +
      selected,
    async (t) => {
      const lists = [list("main", selected ? [player(1)] : []), list("other")];
      const page = await open(t, { lists }, ({ ui }) =>
        h(ui.BookmarkButton, player(1)),
      );
      assert.equal(page.controls.bookmark["aria-pressed"], selected);
      page.elsewhere({ activeList: "other" });
      await page.click("bookmark");
      assert.equal(page.read().activeList, "other");
      assert.deepEqual(
        page.read().lists.map((row) => row.entries.map(id)),
        [selected ? [] : [id(player(1))], []],
      );
    },
  );
  test(
    "repeating the displayed bookmark action after the other tab already performed it, selected=" +
      selected,
    async (t) => {
      const page = await open(
        t,
        { lists: [list("main", selected ? [player(1)] : [])] },
        ({ ui }) => h(ui.BookmarkButton, player(1)),
      );
      page.elsewhere({ lists: [list("main", selected ? [] : [player(1)])] });
      await page.click("bookmark");
      assert.deepEqual(
        page.read().lists[0].entries.map(id),
        selected ? [] : [id(player(1))],
      );
      assert.equal(
        page.current().isFavorite("players", id(player(1))),
        !selected,
      );
    },
  );
}

test("the visitor can remove an existing bookmark but a new one requires an account", async (t) => {
  const page = await open(
    t,
    { lists: [list("main", [player(1)])] },
    ({ ui }) => h(ui.BookmarkButton, player(1)),
    0,
  );
  await page.click("bookmark");
  assert.deepEqual(page.read().lists[0].entries, []);
  await page.click("bookmark");
  assert.ok(page.current().message);
  assert.deepEqual(page.read().lists[0].entries, []);
});

test("a comparison follows the newly freed place and refuses a late fifth entry", async (t) => {
  const page = await open(t, { comparison: [1, 2, 3, 4].map(player) });
  page.elsewhere({ comparison: [1, 2, 3].map(player) });
  await page.act(() => page.current().toggleComparison(player(5)));
  assert.deepEqual(
    page.read().comparison.map(id),
    [1, 2, 3, 5].map(player).map(id),
  );
  await page.act(() => page.current().toggleComparison(player(6)));
  assert.ok(page.current().message);
  assert.deepEqual(
    page.read().comparison.map(id),
    [1, 2, 3, 5].map(player).map(id),
  );
});

test("a comparison already filled in another tab refuses a fifth choice with notice", async (t) => {
  const page = await open(t, { comparison: [1, 2, 3].map(player) });
  page.elsewhere({ comparison: [1, 2, 3, 4].map(player) });
  await page.act(() => page.current().toggleComparison(player(5)));
  assert.ok(page.current().message);
  assert.deepEqual(
    page.read().comparison.map(id),
    [1, 2, 3, 4].map(player).map(id),
  );
});

for (const stored of [[3, 4], [3, 4, 5], [1, 3], [3]]) {
  test("replacement pair preserves stored comparisons " + stored, async (t) => {
    const page = await open(t, { comparison: [player(3)] }, ({ load }) =>
      h(load("components/PlayerReplacements.jsx").default, {
        fallback: player(1),
      }),
    );
    page.elsewhere({ comparison: stored.map(player) });
    await page.click("pair");
    const others = stored.filter((n) => n !== 1);
    const full = others.length > 2;
    assert.deepEqual(
      page.read().comparison.map(id),
      (full ? stored : [1, ...others, 2]).map(player).map(id),
    );
    assert.equal(page.current().comparing, !full);
    assert.equal(Boolean(page.current().message), full);
    if (!full) assert.equal(page.read().comparison[0].replaces, true);
  });
}

const follow = ({ load, f }) =>
  h(load("components/account/AccountFollowTab.jsx").default, {
    page: { f, competitions: [] },
  });
test("choosing an unmarked suggestion does not remove a save made in another list", async (t) => {
  const page = await open(t, { lists: [list("main"), list("other")] }, follow);
  await page.click("addPlayer");
  assert.equal(page.controls.suggestion["aria-pressed"], false);
  page.elsewhere({ lists: [list("main"), list("other", [player(1)])] });
  await page.click("suggestion");
  assert.deepEqual(
    page.read().lists.map((row) => row.entries.map(id)),
    [[], [player(1).id]],
  );
});
test("the Follow tab applies the same free player limits as a bookmark", async (t) => {
  const entries = Array.from({ length: 10 }, (_, i) => player(i + 2));
  const page = await open(t, { lists: [list("main", entries)] }, follow, 1);
  await page.click("addPlayer");
  await page.click("suggestion");
  assert.deepEqual(page.read().lists[0].entries.map(id), entries.map(id));
  assert.ok(page.current().message);
});
test("undo restores the memberships actually removed, without losing later stars", async (t) => {
  const lists = [list("main", [player(1)]), list("other")];
  const page = await open(t, { lists }, follow);
  page.elsewhere({ lists: [lists[0], list("other", [player(1)])] });
  await page.click("follow-star");
  assert.deepEqual(
    page.read().lists.map((row) => row.entries),
    [[], []],
  );
  page.elsewhere({ lists: [list("main"), list("other", [player(3)])] });
  await page.click("undo");
  assert.deepEqual(
    page.read().lists.map((row) => row.entries.map(id)),
    [[1], [1, 3]].map((ns) => ns.map(player).map(id)),
  );
});
test("a return date keeps its recorded month west of UTC", async (t) => {
  const page = await open(t, { lists: [list("main", [player(1)])] }, follow);
  assert.match(page.controls.returnDate, /Mar 2099/);
});

test("a full search list keeps the draft visible and explains why it cannot be saved", async (t) => {
  const views = Array.from({ length: 49 }, (_, i) => ({
    id: String(i),
    name: "View " + i,
    query: "q=" + i,
  }));
  const page = await open(t, { views }, ({ ui }) => h(ui.SavedViews));
  await page.click("button button-secondary");
  const submit = () =>
    page.act(() =>
      page.controls["research-inline-form"].onSubmit({ preventDefault() {} }),
    );
  const type = (value) =>
    page.act(() => page.controls.input.onChange({ target: { value } }));
  await type("Last");
  await submit();
  assert.equal(page.read().views.at(-1).name, "Last");
  assert.equal(page.controls.input.value, "");
  const before = page.read().views;
  await type("Keep this");
  await submit();
  assert.deepEqual(page.read().views, before);
  assert.equal(page.controls.input.value, "Keep this");
  assert.match(page.controls.warning, /50/);
  await page.click("icon-button");
  await submit();
  assert.equal(page.read().views.at(-1).name, "Keep this");
  assert.equal(page.controls.input.value, "");
});

test("a delayed storage notification cannot erase the fiftieth search or the new draft", async (t) => {
  const page = await open(t, {}, ({ ui }) => h(ui.SavedViews));
  await page.click("button button-secondary");
  await page.act(() =>
    page.controls.input.onChange({ target: { value: "Other tab is full" } }),
  );
  page.elsewhere({
    views: Array.from({ length: 50 }, (_, i) => ({
      id: String(i),
      name: "View " + i,
      query: "q=" + i,
    })),
  });
  await page.act(() =>
    page.controls["research-inline-form"].onSubmit({ preventDefault() {} }),
  );
  assert.equal(page.current().data.views.at(-1)?.name, "View 49");
  assert.equal(page.controls.input.value, "Other tab is full");
  assert.match(page.controls.warning, /50/);
});
