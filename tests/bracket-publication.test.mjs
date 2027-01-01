import test from "node:test";
import assert from "node:assert/strict";
import { defaultI18nStub, React } from "./support/render-component.mjs";
import { mount, tree } from "./support/render-tree.mjs";
import { FEATURED_EUROPE_IDS } from "../dashboard/frontend/src/services/competition-selector.js";
import { WORLD_CUP_ID } from "../dashboard/frontend/src/services/cup-catalog.js";

const game = { id: "m_a", date: "2029-03-16", status: "finished",
  home_team: { id: "a", name: "England" }, away_team: { id: "b", name: "Spain" }, score_home: 1, score_away: 0 };
const defaults = { competition: { id: FEATURED_EUROPE_IDS[0] }, season: "2028/2029", matches: [game] };
const rounds = name => ({ m_a: { name } });

async function bracket(t) {
  const page = await mount(t);
  const manifest = { publicationVersion: "published-1" };
  let shown;
  const calls = [];
  const resources = tree()("services/resources.js");
  const { default: Bracket } = tree({
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "hooks/FootballContext.jsx": { useFootballData: () => ({ manifest }) },
    "components/KnockoutBracket.jsx": { __esModule: true, default: ({ matches }) => {
      shown = matches.map(m => m.roundName);
      return null;
    }},
    "components/UI.jsx": { AsyncState: ({ resource, children }) => {
      if (!resource.loading && !resource.error) return children(resource.value);
      shown = resource.loading ? "pending" : "failed";
      return null;
    }},
    "services/resources.js": { ...resources, json: async url => {
      calls.push(url);
      if (manifest.publicationVersion === "offline") throw new Error("HTTP 503");
      return { matches: rounds(manifest.publicationVersion === "published-1" ? "1/4" : "1/2") };
    }},
    "services/cup-worker-client.js": { cupWorkerSnapshot: async () => { calls.push("world"); throw new Error("offline"); } },
  })("components/NativeKnockoutBracket.jsx");
  return { calls, manifest, async show(props, key = "page") {
    await page.render(React.createElement(Bracket, { key, ...defaults, ...props }));
    return shown;
  }};
}

test("supplied rounds stay authoritative while mounted and on reopening", async t => {
  const { show, manifest, calls } = await bracket(t);
  assert.deepEqual(await show({ rounds: rounds("1/4") }), ["1/4"]);
  manifest.publicationVersion = "published-2";
  assert.deepEqual(await show({ rounds: rounds("1/2") }), ["1/2"]);
  assert.deepEqual(await show({ rounds: rounds("Final") }, "again"), ["Final"]);
  assert.deepEqual(calls, []);
});

test("a missing round map need not hide labelled fixtures during a matchday outage", async t => {
  const { show, manifest, calls } = await bracket(t);
  manifest.publicationVersion = "offline";
  assert.deepEqual(await show({ matches: [{ ...game, round_name: "1/2" }] }), ["1/2"]);
  assert.deepEqual(calls, []);
  assert.equal(await show({}), "failed");
});

test("matchdays supplement bare fixtures without replacing a newer fixture label", async t => {
  const { show, calls } = await bracket(t);
  assert.deepEqual(await show({}), ["1/4"]);
  const bare = { ...game, id: "another" };
  assert.deepEqual(await show({ matches: [{ ...game, round_name: "1/2" }, bare] }), ["1/2"]);
  assert.equal(calls.length, 1);
});

test("bare fixtures read matchdays once per publication", async t => {
  const { show, manifest, calls } = await bracket(t);
  assert.deepEqual(await show({}), ["1/4"]);
  manifest.publicationVersion = "published-2";
  assert.deepEqual(await show({}), ["1/2"]);
  assert.deepEqual(await show({}, "again"), ["1/2"]);
  assert.equal(calls.length, 2);
});

test("the World Cup tries its archive and keeps current supplied rounds on failure", async t => {
  const { show, calls } = await bracket(t);
  const competition = { id: WORLD_CUP_ID };
  assert.deepEqual(await show({ competition, rounds: rounds("1/4") }), ["1/4"]);
  assert.deepEqual(await show({ competition, rounds: rounds("1/2") }), ["1/2"]);
  assert.deepEqual(calls, ["world"]);
});
