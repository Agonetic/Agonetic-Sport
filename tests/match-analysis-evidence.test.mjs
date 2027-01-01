import test from "node:test";
import assert from "node:assert/strict";
import {
  defaultI18nStub,
  React,
  renderToStaticMarkup,
} from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";
import { matchPhases } from "../dashboard/frontend/src/services/match-phases.js";
import { openPage } from "./support/drive-component.mjs";
import {
  eventLens,
  windowOf,
  windowStats,
  passing,
} from "../dashboard/frontend/src/services/match-lens.js";

const match = {
  id: "m_aaaaaa",
  status: "finished",
  home: { id: "a", name: "Home" },
  away: { id: "b", name: "Away" },
};
const pack = { finishes: [], markers: [] };
const load = tree({
  "i18n/I18nProvider.jsx": defaultI18nStub,
  "hooks/FootballContext.jsx": { useFootballData: () => ({}) },
});
const Networks = load("components/MatchPassNetwork.jsx").default;
const { Momentum } = load("components/MatchLens.jsx");
const sequence = (points) =>
  points.map(([x, y], seq) => {
    const [ex, ey] = points[seq + 1] ?? [];
    const player = ["p_a", "p_b", "p_c", "p_a"][seq];
    return {
      x,
      y,
      ex,
      ey,
      side: "home",
      chain: 1,
      seq,
      period: 1,
      at: 65 + seq * 2,
      player,
      name: player,
      kind: ex == null ? "loss" : "pass",
      complete: ex != null,
    };
  });
const actions = sequence([
  [55, 5],
  [56, 1],
  [72, 12],
  [89, 13],
]);

test("a break substitution follows added time, a final red follows the last goal, goals keep the score before the shot", () => {
  const first = {
    id: "g1",
    kind: "shot",
    side: "home",
    goal: true,
    period: 1,
    seq: 0,
    name: "Pat",
    x: 90,
    y: 50,
    chain: 1,
    at: 2800,
  };
  const last = { ...first, id: "g2", period: 2, seq: 1, chain: 2, at: 5000 };
  const lens = eventLens(
    matchPhases(
      {
        actions: [first, last],
        markers: [
          { kind: "red", period: 1, at: 30 },
          { kind: "sub", period: 2, at: 2700 },
          { kind: "red", period: 2, at: 5001 },
        ],
      },
      [first, last],
    ),
  );
  const markers = (mode) =>
    windowOf(lens, { mode }).markers.map((m) => m.id ?? m.kind);
  assert.deepEqual(markers("home"), ["sub", "red", "g2"]);
  assert.deepEqual(markers("draw"), ["red", "g1"]);
  assert.deepEqual(markers("away"), []);
});

for (const measured of [false, true])
  test(
    measured
      ? "a flat measured surface really adds zero threat"
      : "missing threat stays absent in the window, the possession and the pass pair",
    () => {
      const view = windowOf(
        eventLens({
          ...pack,
          actions,
          surface: measured ? Array(96).fill(0) : null,
        }),
        { mode: "all" },
      );
      const expected = measured ? 0 : null;
      assert.equal(view.actions[0].xt, expected);
      assert.equal(windowStats(view.actions).xt, expected);
      assert.equal(windowStats(view.actions).lost, expected);
      assert.equal(view.attacks[0].xt, expected);
      assert.equal(passing(view, match)[0].edges[0].xt, expected);
    },
  );

test("momentum selects an available measure when threat was not measured", async (t) => {
  const page = openPage(t);
  const lens = (surface) => eventLens({ ...pack, actions, surface });
  const chart = await page.mount(Momentum, {
    match,
    view: lens(Array(96).fill(0)),
  });
  const selected = () =>
    chart.find((e) => e.props["data-metric"] && e.props["aria-pressed"]).props[
      "data-metric"
    ];
  assert.equal(selected(), "xt");
  await chart.render({ match, view: lens(null) });
  assert.equal(selected(), "entries");
  assert.equal(
    chart.has((e) => e.props["data-metric"] === "xt"),
    false,
  );
  assert.equal(
    chart
      .find((e) => e.props.title === "window")
      .props.figures.some(([key]) => key === "xt"),
    false,
  );
});

test("a no-shot possession without a surface shows neither invented threat nor a shot label", () => {
  const { NoShot } = load("components/MatchLens.jsx");
  const view = windowOf(
    eventLens({
      ...pack,
      actions: sequence([
        [77, 50],
        [88, 51],
      ]),
    }),
    { mode: "all" },
  );
  const html = renderToStaticMarkup(
    React.createElement(NoShot, { match, view }),
  );
  assert.ok(html.includes('data-attack="0"'));
  assert.ok(!html.includes("+—") && !html.includes("xG"));
});

test("when a pair disappears, pitch and sidebar fall back to the same player", async (t) => {
  const page = openPage(t);
  const lens = eventLens({ ...pack, actions });
  const networks = passing(lens, match);
  const [filtered] = passing(lens, match, null, true);
  const root = await page.mount(Networks, {
    match,
    networks,
    target: "p_a,p_b",
  });
  const node = root.find((e) => e.props.initialPlayers);
  const panel = await page.mount(node.type, node.props);
  const pins = () => panel.all((e) => e.props.pin).map((e) => e.props.pin);
  const pair = ["p_a", "p_b"];
  assert.deepEqual(pins(), [pair, pair]);
  await panel.render({ ...node.props, network: filtered });
  assert.deepEqual(pins(), [["p_a"], ["p_a"]]);
  assert.ok(panel.has((e) => e.props.direction === "both"));
  await panel.render(node.props);
  assert.deepEqual(pins(), [pair, pair]);
  const invalid = await page.mount(node.type, {
    ...node.props,
    initialPlayers: ["p_a", "p_a"],
  });
  assert.equal(
    invalid.has((e) => e.props.pin?.length),
    false,
  );
});

test("the selected pass keeps its arrow and count near the touchline", () => {
  const actions = sequence([
    [55, 5],
    [56, 1],
    [53, 12],
  ]);
  const networks = passing(eventLens({ ...pack, actions }), match);
  const html = renderToStaticMarkup(
    React.createElement(Networks, { match, networks, target: "p_a,p_b" }),
  );
  assert.ok(html.includes('data-from="p_a" data-to="p_b"'));
  assert.ok(html.includes("<polygon"));
});

test("the pressing chart and the table use the same height before and after rounding", () => {
  const Page = load("components/MatchPhases.jsx").default;
  for (const [x, expected] of [
    [46, "37.5"],
    [47, "37.8"],
  ]) {
    const defence = [25, 36, x].map((x, i) => ({
      x,
      y: 50,
      period: 1,
      at: i,
      side: "home",
      seq: i,
      kind: "recovery",
      name: "Pat",
    }));
    const html = renderToStaticMarkup(
      React.createElement(Page, {
        match,
        data: { defence },
        topic: "pressing",
        review: {},
      }),
    );
    const heights = [...html.matchAll(/(\d\d[.,]\d) m</g)].map((m) =>
      m[1].replace(",", "."),
    );
    assert.deepEqual(heights, [expected, expected]);
  }
});

test("without a surface even the side with no events has no territory xT estimate", async (t) => {
  const page = openPage(t);
  const { ThreatField } = load("components/MatchLens.jsx");
  const territory = (surface) =>
    windowOf(eventLens({ ...pack, actions, surface }), { mode: "first" });
  const map = await page.mount(ThreatField, { match, view: territory(null) });
  const xt = () =>
    map
      .find((e) => e.props.title === "territory")
      .props.figures.find(([key]) => key === "xt");
  assert.equal(xt(), undefined);
  await map.render({ match, view: territory(Array(96).fill(0)) });
  assert.deepEqual(xt(), ["xt", 0, 0, 2]);
});
