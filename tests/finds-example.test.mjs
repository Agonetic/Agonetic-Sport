import test from "node:test";
import assert from "node:assert/strict";
import { openPage } from "./support/drive-component.mjs";
import { tree } from "./support/render-tree.mjs";
import { defaultI18nStub } from "./support/render-component.mjs";

const named = (name) => (node) => node.type?.name === name;
const quiet = () => null;
const stubs = {
  "next/link": quiet,
  "hooks/FootballContext.jsx": { useFootballData: () => ({ season: "2026/2027", href: (_, { id }) => "/" + id }) },
  "hooks/useStaticRender.js": { useStaticHydration: () => false },
  "hooks/useToolState.js": () => [{ poste: "M", profil: "keeper", moins: 900 }, quiet],
  "hooks/useBoxWidth.js": quiet,
  "i18n/I18nProvider.jsx": defaultI18nStub,
  "i18n/tools.js": { useTools: () => ({ tl: String }) },
  "services/duel.js": {},
  "components/tools/Range.jsx": quiet,
  "components/ToolView.jsx": { __esModule: true, default: quiet, ToolFailed: function ToolFailed() {} },
  "components/PlanGate.jsx": function PlanGate() {},
  "components/PlayerTruth.jsx": {},
  "components/SeasonTip.jsx": quiet,
  "components/UI.jsx": { Segments: quiet, Skeleton: function Skeleton() {} },
};

async function show(t, access, read) {
  const page = openPage(t);
  const load = tree({
    ...stubs,
    "hooks/useAccess.js": { useAccess: () => access, useDepth: () => ({ depth: "full" }) },
    "services/resources.js": { useResource: (key, loader, enabled) => enabled ? read(key, loader) : {} },
  });
  const parent = await page.mount(load("components/tools/Finds.jsx").default);
  const child = parent.find(named(access === "open" ? "FindsTool" : "FindsExample"));
  return { page, child, view: await page.mount(child.type, child.props) };
}

test("a failed static example can retry the public player without opening the full list", async (t) => {
  const requests = [];
  const old = globalThis.fetch;
  t.after(() => { globalThis.fetch = old; });
  globalThis.fetch = async (url) => {
    requests.push(String(url));
    return Response.json({ player: { id: "p_aaaaa1", name: "One" }, parts: [], minutes: 90, chance: 0.1 });
  };
  let state = {};
  const { child, view } = await show(t, "locked", (key, loader) => {
    assert.equal(key, "tool-example:2026/2027");
    return { ...state, retry: async () => { state = { value: await loader() }; } };
  });
  assert.ok(view.has(named("Skeleton")));
  state = { value: { failed: true } };
  await view.render(child.props);
  assert.ok(view.has(named("PlanGate")));
  assert.equal(view.has(named("Skeleton")), false);
  await view.fire(named("ToolFailed"), "onRetry");
  await view.render(child.props);
  assert.deepEqual(requests, ["/api/finds/2026-2027"]);
  assert.equal(view.find(named("Card")).props.name, "One");
  assert.ok(view.has(named("PlanGate")));
  state = { error: new Error("HTTP 404") };
  await view.render(child.props);
  assert.equal(view.has(named("Skeleton")), false);
  assert.equal(view.has(named("Card")), false);
  assert.ok(view.has(named("PlanGate")));
});

test("the player button and its dot use the same bounds at either end of the funnel", async (t) => {
  const profiles = [[23, 41, 1], [31, 65, 5], [37, 300, 10]].map(([passesAccurate, touches, duelsWon], i) => ({
    id: "p_" + i, name: "Player " + i, minutes: 90, matches: 1, teams: [],
    stats: Object.fromEntries(Object.entries({ passesAccurate, touches, duelsWon, duelsLost: 10 - duelsWon, passesAttempted: 37 })
      .map(([key, sum]) => [key, { sum, count: 1, minutes: 90 }])),
  }));
  const { page, view } = await show(t, "open", () => ({ value: profiles }));
  const funnel = view.find(named("Funnel"));
  const graph = await page.mount(funnel.type, funnel.props);
  const chart = graph.find(named("Chart"));
  const dots = chart.props.children(360, 400).props.children.find((group) => group?.[0]?.type === "circle");
  const buttons = chart.props.over(360, 400);
  assert.equal(dots.length, 3);
  assert.deepEqual(dots.map((c) => c.props.cy).sort((a,b) => a - b).filter((y) => y <= 12 || y >= 372), [12, 372]);
  assert.deepEqual(buttons.map((b) => b.props.style.top), dots.map((c) => c.props.cy));
});
