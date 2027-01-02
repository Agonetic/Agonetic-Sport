// docs/audits/2026-12-26/FAILURE_MODES_ARCHIVES_FIRST.md: the archives' page holds its first list in its HTML (AF1, AF2, AF5
// fail on main).
import test from "node:test";
import assert from "node:assert/strict";
import vm from "node:vm";
import {
  compile,
  React,
  renderToStaticMarkup,
  src,
} from "./support/render-component.mjs";
import { openPage } from "./support/drive-component.mjs";

const { prepareDirectoryBootstrap } =
  await import("../dashboard/frontend/src/server/directory-bootstrap.js");
const { ARCHIVE_ASKED, archiveReadKey, openingArchiveQuery } = await src(
  "services/archive-read.js",
);

const NOW = Date.parse("2026-12-26T12:00:00Z");
const SEASON = "2024/2025";
const MANIFEST = {
  defaultSeason: "2026/2027",
  publicationVersion: "42",
  seasons: [{ id: "2026/2027" }],
  competitions: [],
};
const LIST = {
  data: { season: SEASON, competitions: [], matches: [{ key: "m1" }] },
  pagination: { page: 1, pages: 7, total: 345, limit: 50 },
  meta: { version: "a" },
};
const LIST_PATH = `/api/read/archive?competition=all&limit=50&page=1&season=2024%2F2025`;
const LIST_KEY = `archive:read:42:competition=all&limit=50&page=1&season=2024%2F2025`;
const INDEX_KEY = "archive:indexes:42";
const index = (kind) => `/api/archives/index?kind=${kind}`;

function api(answers = {}) {
  const asked = [];
  const read = async (path) => {
    asked.push(path);
    const answer = {
      "/api/dashboard/manifest": MANIFEST,
      [index("results")]: { seasons: [{ id: "2020/2021" }] },
      [index("goals")]: { seasons: [{ id: SEASON }, { id: "2023/2024" }] },
      [LIST_PATH]: LIST,
      ...answers,
    }[path];
    if (answer === undefined) throw new Error("HTTP 503");
    return answer;
  };
  return Object.assign(read, { asked });
}

test("AF1: the page holds the first list of the latest season, under the key the browser reads", async () => {
  const read = api();
  const page = await prepareDirectoryBootstrap("archives", read, NOW);
  assert.deepEqual(page.resources[LIST_KEY], LIST);
  assert.equal(page.resources[INDEX_KEY][0].id, SEASON);
  assert.equal(archiveReadKey("42", openingArchiveQuery(SEASON)), LIST_KEY);
  assert.equal(read.asked.filter((path) => path === LIST_PATH).length, 1);
});

test("AF2: a page kept for more than a day does not show its list as today's", async () => {
  const page = await prepareDirectoryBootstrap("archives", api(), NOW);
  assert.deepEqual(page.resourceUntil, { [LIST_KEY]: NOW + 24 * 3600_000 });
});

test("AF3: without the list, or with an empty one, the page is made as before", async () => {
  for (const list of [undefined, null, { ...LIST, data: { matches: [] } }]) {
    const page = await prepareDirectoryBootstrap(
      "archives",
      api({ [LIST_PATH]: list }),
      NOW,
    );
    assert.deepEqual(Object.keys(page.resources), ["manifest", INDEX_KEY]);
    assert.equal(page.resourceUntil, undefined);
  }
});

test("AF4: without the seasons, no list is asked for", async () => {
  const read = api({ [index("results")]: undefined, [index("goals")]: undefined });
  const page = await prepareDirectoryBootstrap("archives", read, NOW);
  assert.deepEqual(Object.keys(page.resources), ["manifest"]);
  assert.equal(read.asked.includes(LIST_PATH), false);
});

test("one unavailable index cannot declare an earlier season the latest, or the archive empty", async () => {
  for (const [missing, present] of [["goals", "results"], ["results", "goals"]]) {
    for (const seasons of [[], [{ id: "2020/2021" }]]) {
      const read = api({ [index(missing)]: undefined, [index(present)]: { seasons } });
      const page = await prepareDirectoryBootstrap("archives", read, NOW);
      assert.deepEqual(Object.keys(page.resources), ["manifest"]);
      assert.ok(!read.asked.some((path) => path.startsWith("/api/read/archive?")));
    }
  }
  const empty = { seasons: [] };
  const page = await prepareDirectoryBootstrap("archives", api({ [index("results")]: empty, [index("goals")]: empty }), NOW);
  assert.deepEqual(page.resources[INDEX_KEY], []);
});

/** The page's own first script, as the browser runs it: whether the list is hidden before it is drawn. */
async function hides(search, { until = NOW + 1, asks = ARCHIVE_ASKED } = {}) {
  const { ifOldScript } = await compile("components/IfOld.jsx", {
    "../services/resource-bootstrap.js": {},
  });
  let hidden = false;
  vm.runInNewContext(ifOldScript(until, { asks }), {
    location: { search, hash: "" },
    Date: { now: () => NOW },
    document: { head: { insertAdjacentHTML: () => (hidden = true) } },
  });
  return hidden;
}

test("AF5: an address that asks for another list, or an old page, never shows this one", async () => {
  for (const search of ["", "?season=2026/2027", "?focus=all&as=", "?team=x"])
    assert.equal(await hides(search), false, search);
  for (const search of [
    "?as=2010-2011",
    "?focus=all&ac=bundesliga",
    "?aq=lyon",
    "?ap=2",
    "?m=r:1",
    "?v=41",
  ])
    assert.equal(await hides(search), true, search);
  assert.equal(await hides("", { until: NOW - 1 }), true);
  // The pages that name no parameter keep their script.
  assert.equal(await hides("?as=2010-2011", { asks: "location.hash[1]" }), false);
});

test("AF6: the list the HTML brought is not the starting point of the address's own", async () => {
  const keys = [];
  let hydrating = true;
  const address = new URLSearchParams("aq=lyon");
  const { default: Archive } = await compile("components/Archive.jsx", {
    react: {
      ...React,
      createElement(type, props, ...children) {
        if (type?.name === "SeasonArchive") {
          keys.push([props.key, props.params.get("aq")]);
          return null;
        }
        return React.createElement(type, props, ...children);
      },
    },
    "next/link": {},
    "next/navigation": {
      usePathname: () => "/archives",
      useSearchParams: () => address,
      useRouter: () => ({}),
    },
    "./BackLink.jsx": {},
    "./IfOld.jsx": {},
    "./CompetitionPicker.jsx": {},
    "./SeasonSelect.jsx": {},
    "./Icon.jsx": {},
    "./UI.jsx": { AsyncState: ({ resource, children }) => children(resource.value) },
    "../services/catalog-client.js": {},
    "../services/archive-read.js": await src("services/archive-read.js"),
    "../services/regulation-score.js": await src("services/regulation-score.js"),
    "../services/archive.js": {},
    "../services/format.js": {},
    "../services/competition-selector.js": {},
    "../services/route-data.js": { publicPathname: (path) => path },
    "../services/resources.js": { useResource: () => ({ value: [{ id: SEASON }] }) },
    "../hooks/FootballContext.jsx": { useFootballData: () => ({}) },
    "../hooks/useDebouncedValue.js": {},
    "../hooks/useStaticRender.js": {
      useStaticHydration: () => hydrating,
      useStaticQuery: (query) => (hydrating ? new URLSearchParams() : query),
    },
  });
  const draw = () => renderToStaticMarkup(React.createElement(Archive));
  draw();
  hydrating = false;
  draw();
  address.delete("aq");
  hydrating = true;
  draw();
  hydrating = false;
  draw();
  assert.deepEqual(keys, [
    ["html", null],
    [SEASON, "lyon"],
    // Nothing asked: the list that was drawn stays.
    [SEASON, null],
    [SEASON, null],
  ]);
});

/** The season's component, as the page draws it. */
function seasonOf(Archive) {
  let found = null;
  const find = (node) => {
    if (Array.isArray(node)) return node.forEach(find);
    if (!React.isValidElement(node)) return;
    if (node.type?.name === "SeasonArchive") found = node;
    else if (typeof node.props.children === "function") find(node.props.children([{ id: SEASON }]));
    else find(node.props.children);
  };
  renderToStaticMarkup(React.createElement(() => (find(Archive()), null)));
  return found;
}

/** The season's list on a real React root: `page.hydrated` once the code runs, `page.list` what the read holds. */
async function seasonList(browser) {
  const page = { hydrated: false, list: LIST };
  const none = () => null;
  const { default: Archive } = await compile("components/Archive.jsx", {
    "next/link": {},
    "next/navigation": {
      usePathname: () => "/archives",
      useSearchParams: () => new URLSearchParams(),
      useRouter: () => ({}),
    },
    "./BackLink.jsx": {},
    "./IfOld.jsx": { __esModule: true, default: none },
    "./CompetitionPicker.jsx": { CompetitionPicker: none },
    "./SeasonSelect.jsx": { __esModule: true, default: none },
    "./Icon.jsx": { __esModule: true, default: none },
    "./UI.jsx": {
      AsyncState: ({ resource, children }) =>
        resource.value ? children(resource.value) : "waits",
      Pager: none,
      Skeleton: none,
    },
    "../services/catalog-client.js": {},
    "../services/archive-read.js": await src("services/archive-read.js"),
    "../services/regulation-score.js": await src("services/regulation-score.js"),
    "../services/archive.js": await src("services/archive.js"),
    "../services/format.js": { date: (day) => day },
    "../services/competition-selector.js": { orderedCompetitions: () => [] },
    "../services/route-data.js": { publicPathname: (path) => path },
    "../services/resources.js": {
      useResource: (key) =>
        key.startsWith("archive:indexes:")
          ? { value: [{ id: SEASON }] }
          : { value: page.list, loading: !page.list },
    },
    "../hooks/FootballContext.jsx": {
      useFootballData: () => ({ manifest: { publicationVersion: "42" } }),
    },
    "../hooks/useDebouncedValue.js": { __esModule: true, default: (value) => value },
    "../hooks/useStaticRender.js": {
      useHydrated: () => page.hydrated,
      useStaticHydration: () => !page.hydrated,
      useStaticQuery: (query) => query,
    },
  });
  const season = seasonOf(Archive);
  const view = await browser.mount(season.type, season.props);
  return Object.assign(page, {
    async shows(change) {
      Object.assign(page, change);
      await view.render(season.props);
      const html = view.html();
      return html.includes("waits") ? "waits" : /data-archive-match="(\w+)"/.exec(html)?.[1];
    },
  });
}

test("AF2: the list of a page too old does not come back when the code runs; a younger one stays while it is read again", async (t) => {
  const list = { ...LIST, data: { ...LIST.data, matches: [{ key: "m1", date: "2024-11-08", notes: [], score: [1, 0] }] } };
  const browser = openPage(t), old = await seasonList(browser);
  assert.equal(await old.shows({ list }), "m1", "the hydration draws what the HTML has, hidden");
  assert.equal(await old.shows({ hydrated: true, list: undefined }), "waits");
  assert.equal(await old.shows({ list }), "m1");
  const young = await seasonList(browser);
  await young.shows({ list });
  assert.equal(await young.shows({ hydrated: true }), "m1");
  assert.equal(await young.shows({ list: undefined }), "m1", "a new publication, not answered yet");
});
