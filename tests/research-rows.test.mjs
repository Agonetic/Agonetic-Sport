import test from "node:test";
import assert from "node:assert/strict";
import { defaultI18nContext, React } from "./support/render-component.mjs";
import { mount, tree } from "./support/render-tree.mjs";

const h = React.createElement;
const player = { kind: "players", id: "p_1", name: "One", season: "2028/2029" };
const other = { kind: "players", id: "p_2", name: "Two" };
const club = { kind: "clubs", id: "t_1", name: "Club" };
const main = { id: "main", name: "First", entries: [player, other, club] };

async function saved(t, lists = [main], activeList = "main") {
  const page = await mount(t);
  let raw = JSON.stringify({ version: 1, activeList, lists });
  window.localStorage = {
    getItem: () => raw,
    setItem: (_, value) => (raw = value),
  };
  const links = [],
    builds = [],
    bookmarks = [],
    media = [],
    feedback = [];
  const Football = React.createContext(null);
  const Language = React.createContext(defaultI18nContext);
  const load = tree({
    react: {
      ...React,
      createElement(type, props, ...children) {
        if (props?.className?.startsWith("research-bookmark"))
          bookmarks.push(props);
        return h(type, props, ...children);
      },
    },
    "hooks/FootballContext.jsx": {
      useFootball: () => React.useContext(Football),
    },
    "i18n/I18nProvider.jsx": { useI18n: () => React.useContext(Language) },
    "next/link": {
      __esModule: true,
      default(props) {
        links.push(props);
        return props.children;
      },
    },
    "components/UI.jsx": { Media: (props) => (media.push(props), null) },
    "components/Icon.jsx": { __esModule: true, default: () => null },
    "components/PageFeedback.jsx": {
      __esModule: true,
      default: (props) => (feedback.push(props), null),
    },
  });
  const { ResearchProvider, useResearch } = load("hooks/ResearchContext.jsx");
  const { ResearchLists } = load("components/ResearchUI.jsx");
  let current;
  function Probe() {
    current = useResearch();
    return null;
  }
  const route =
    (query = "focus=all") =>
    (path, params) => {
      if (params.id) builds.push(params.id);
      return path + "?" + new URLSearchParams(params) + "&" + query;
    };
  let context = { season: "2029/2030", href: route() };
  const show = async (kind = "players", patch, lang = defaultI18nContext) => {
    context = { ...context, ...patch };
    await page.render(
      h(
        Language.Provider,
        { value: lang },
        h(
          Football.Provider,
          { value: context },
          h(ResearchProvider, null, h(Probe), h(ResearchLists, { kind })),
        ),
      ),
    );
  };
  return {
    show,
    route,
    links,
    builds,
    bookmarks,
    media,
    feedback,
    reset() {
      for (const seen of [links, builds, bookmarks, media, feedback])
        seen.length = 0;
    },
    current: () => current,
    act: page.act,
    update: (patch) =>
      page.act(() => current.update((data) => ({ ...data, ...patch }))),
  };
}

test("unrelated updates, a renewed URL builder and removing a neighbour leave unchanged saved rows alone", async (t) => {
  const { show, route, reset, links, builds, bookmarks, media, current, act } =
    await saved(t);
  await show();
  assert.equal(links.length, 2);
  assert.deepEqual(builds, ["p_1", "p_2"]);
  const first = bookmarks[0];
  const before = current().currentList.entries[1];
  reset();
  await act(() => current().setMessage("Storage unavailable"));
  assert.deepEqual(builds, [], "unchanged links");
  await show("players", { href: route() });
  assert.equal(links.length, 0, "same target");
  reset();
  await act(() => first.onClick());
  const remaining = current().currentList.entries;
  assert.deepEqual(
    remaining.map((entry) => entry.id),
    ["p_2", "t_1"],
  );
  assert.notEqual(
    remaining[0],
    before,
    "the store revalidated the other player",
  );
  assert.deepEqual(builds, [], "do not rebuild surviving links on removal");
  assert.equal(
    links.length + media.length + bookmarks.length,
    0,
    "unchanged rows",
  );
});

test("saved links retain their route, explicit seasons and cleared filters while following new destinations", async (t) => {
  const { show, route, reset, links, media, bookmarks, update } =
    await saved(t);
  await show();
  assert.equal(links[0].prefetch, false);
  assert.equal(
    links[0].href,
    "/joueurs/?id=p_1&season=2028%2F2029&league=all&q=&gmin=&smin=&stats=&focus=all",
  );
  assert.equal(
    links[1].href,
    "/joueurs/?id=p_2&season=2029%2F2030&league=all&q=&gmin=&smin=&stats=&focus=all",
  );
  assert.equal(media[0].kind, "player");
  reset();
  await show("players", { season: "2030/2031" });
  assert.equal(links.length, 1);
  assert.match(links[0].href, /id=p_2&season=2030%2F2031/);
  reset();
  await show("players", {
    href: route("focus=europe&minutes=11&basis=per90&role=sub"),
  });
  assert.equal(links.length, 2);
  assert.ok(
    links.every(({ href }) =>
      href.endsWith("&focus=europe&minutes=11&basis=per90&role=sub"),
    ),
  );
  reset();
  await update({
    lists: [
      {
        ...main,
        entries: [
          other,
          { ...player, name: "New", imageUrl: "https://image.test/p" },
        ],
      },
    ],
  });
  assert.equal(media.length, 1);
  assert.equal(media[0].name, "New");
  assert.equal(media[0].url, "https://image.test/p");
  assert.match(bookmarks[0]["aria-label"], /New/);
  reset();
  await show(
    "players",
    {},
    { t: (key, vars) => "other " + key + (vars?.name || "") },
  );
  assert.equal(bookmarks.length, 2);
  assert.match(bookmarks[0]["aria-label"], /^other .*Two/);
});

test("a Fantasy list hidden on clubs uses the visible list for links and the active one for bookmarks", async (t) => {
  const fantasy = { id: "fantasy-fpl", name: "Squad", entries: [other] };
  const { show, links, bookmarks, reset, feedback, act, current, update } =
    await saved(t, [main, fantasy], fantasy.id);
  await show();
  assert.equal(feedback[0].entityId, "fpl");
  assert.equal(bookmarks[0]["aria-pressed"], true);
  reset();
  await show("clubs");
  assert.match(links[0].href, /^\/clubs\/\?id=t_1/);
  assert.equal(bookmarks[0]["aria-pressed"], false);
  await act(() => bookmarks[0].onClick());
  assert.equal(current().isFavorite("clubs", club.id), true);
  assert.equal(bookmarks.at(-1)["aria-pressed"], true);
  await update({ activeList: "main" });
  await act(() => bookmarks.at(-1).onClick());
  assert.equal(current().isFavorite("clubs", club.id), false);
  assert.equal(links.at(-1).className, "favorites-empty-cta");
});

test("club and match bookmarks from an active fantasy list survive squad refresh and unlink", async (t) => {
  const { syncSquadToResearchLists } = await import("../dashboard/frontend/src/services/fantasy-squads.js");
  const fantasy = { id: "fantasy-fpl", name: "Squad", entries: [other] };
  const existing = { ...main, entries: [player] };
  const { current, show, act, links, reset } = await saved(t, [existing, fantasy], fantasy.id);
  await show();
  await act(() => current().toggleFavorite(club));
  const game = { kind: "matches", id: "m_1", name: "Match" };
  await act(() => current().toggleFavorite(game));
  const refreshed = { teamName: "Latest", players: [{ name: "Fresh", vegaPlayerId: "p_3" }] };
  for (const roster of [refreshed, null]) {
    await act(() => current().update((before) => syncSquadToResearchLists(before, "fpl", roster)));
    const visible = current().data.lists.find((list) => list.id === "main");
    assert.deepEqual(visible.entries.map((entry) => entry.id), ["p_1", club.id, game.id]);
    if (roster) assert.deepEqual(current().currentList.entries.map((entry) => entry.id), ["p_3"]);
    await show("players");
    reset();
    await show("clubs");
    assert.match(links[0].href, /^\/clubs\/\?id=t_1/);
  }
});
