import test from "node:test";
import assert from "node:assert/strict";
import { defaultI18nStub, React } from "./support/render-component.mjs";
import { mount, tree } from "./support/render-tree.mjs";

const h = React.createElement;
const empty = { __esModule: true, default: () => null };
const player = { kind: "players", id: "p_000001", name: "Player" };
const club = { kind: "clubs", id: "t_000001", name: "Club" };
const match = { kind: "matches", id: "m_000001", name: "Match" };

async function saved(t, kind, entries) {
  const page = await mount(t);
  const element = document.createElement;
  document.createElement = (name) => ({ ...element(name), focus() {} });
  let raw = JSON.stringify({
    version: 1,
    activeList: "main",
    lists: [{ id: "main", name: "First", entries }],
  });
  window.localStorage = {
    getItem: () => raw,
    setItem: (_, value) => (raw = value),
  };
  const links = [],
    controls = {};
  const load = tree({
    react: {
      ...React,
      createElement(type, props, ...children) {
        if (type === "input") controls.input = props;
        if (props?.className?.startsWith("favorites-"))
          controls[props.className] = props;
        if (props?.className?.startsWith("research-bookmark"))
          controls.bookmark = props;
        if (props?.className === "favorites-list-pill")
          controls[props.key] = props;
        return h(type, props, ...children);
      },
    },
    "hooks/FootballContext.jsx": {
      useFootball: () => ({
        href(path, { id }) {
          if (id) links.push(id);
          return path;
        },
      }),
    },
    "next/link": empty,
    "components/UI.jsx": { Media: () => null },
    "components/Icon.jsx": empty,
    "components/PageFeedback.jsx": empty,
    "i18n/I18nProvider.jsx": defaultI18nStub,
  });
  const { ResearchProvider, useResearch } = load("hooks/ResearchContext.jsx");
  const { ResearchLists } = load("components/ResearchUI.jsx");
  let current;
  function Probe() {
    current = useResearch();
    return null;
  }
  await page.render(
    h(ResearchProvider, null, h(Probe), h(ResearchLists, { kind })),
  );
  return {
    links,
    controls,
    current: () => current,
    act: page.act,
    click: (key) => page.act(() => controls[key].onClick()),
    type: (value) =>
      page.act(() => controls.input.onChange({ target: { value } })),
    submit: () =>
      page.act(() =>
        controls["favorites-new-form"].onSubmit({ preventDefault() {} }),
      ),
  };
}

for (const { kind, id } of [player, club, match]) {
  test(`saved ${kind} are not redrawn while naming another list`, async (t) => {
    const page = await saved(t, kind, [player, club, match]);
    const { current, controls, click, type, submit, links } = page;
    assert.deepEqual(links, [id]);
    links.length = 0;
    await click("favorites-new-trigger");
    await type("A");
    await type("Ab");
    assert.equal(controls.input.value, "Ab");
    assert.deepEqual(links, [], "typing must not rebuild saved links");
    await page.act(() => controls.input.onKeyDown({ key: "Escape" }));
    await click("favorites-new-trigger");
    assert.equal(controls.input.value, "");
    await type("Cancel");
    await click("favorites-new-cancel");
    await click("favorites-new-trigger");
    assert.equal(controls.input.value, "");
    await type("  ");
    await submit();
    assert.equal(current().data.lists.length, 1);
    assert.deepEqual(links, []);
    await type("  Second  ");
    await submit();
    assert.equal(current().currentList.name, "Second");
    assert.equal(current().isFavorite(kind, id), false);
    await click("main");
    assert.equal(current().isFavorite(kind, id), true);
    assert.deepEqual(links, [id]);
    assert.equal(controls.bookmark["aria-pressed"], true);
    await click("bookmark");
    assert.equal(current().isFavorite(kind, id), false);
    assert.equal(current().currentList.entries.length, 2);
    await click("favorites-delete");
    assert.equal(current().data.lists.length, 1);
    assert.equal(current().currentList.name, "Second");
  });
}

test("checking every bookmark reads the active list at most once and distinguishes nations from clubs", async (t) => {
  const players = Array.from({ length: 100 }, (_, i) => ({
    ...player,
    id: "p_" + i,
  }));
  const { current, act } = await saved(t, "clubs", [...players, club]);
  let reads = 0;
  for (const entry of current().currentList.entries) {
    const { id } = entry;
    Object.defineProperty(entry, "id", {
      get() {
        reads++;
        return id;
      },
    });
  }
  for (const { kind, id } of players)
    assert.equal(current().isFavorite(kind, id), true);
  assert.equal(current().isFavorite("players", "p_other"), false);
  assert.ok(reads <= players.length + 1, `${reads} entry lookups`);
  assert.equal(current().isFavorite("nations", club.id), false);
  await act(() => current().toggleFavorite({ ...club, kind: "nations" }));
  await act(() => current().toggleFavorite(club));
  assert.equal(current().isFavorite("nations", club.id), true);
  assert.equal(current().isFavorite("clubs", club.id), false);
});

test("a full set of lists explains a rejected creation and keeps the selected list", async (t) => {
  const page = await saved(t, "players", [player]);
  const { current, click, submit, type, act } = page;
  await act(() => current().update((before) => ({
    ...before, activeList: "extra-1",
    lists: [...before.lists, ...Array.from({ length: 99 }, (_, i) => ({ id: "extra-" + i, name: "List " + i, entries: [] }))],
  })));
  await click("favorites-new-trigger");
  await type("One more");
  await submit();
  assert.equal(current().data.lists.length, 100);
  assert.match(current().message, /listes/i);
  assert.equal(current().currentList.id, "extra-1");
  await click("favorites-delete");
  await click("favorites-new-trigger");
  await type("One more");
  await submit();
  assert.equal(current().currentList.name, "One more");
  assert.equal(current().message, "");
});
