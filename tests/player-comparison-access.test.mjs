import assert from "node:assert/strict";
import test from "node:test";
import { defaultI18nStub, React } from "./support/render-component.mjs";
import { mount, tree } from "./support/render-tree.mjs";
import { readDuel } from "../dashboard/frontend/src/services/duel.js";
import { METRIC_PRESETS } from "../dashboard/frontend/src/services/scouting.js";

import { comparisonKey } from "../dashboard/frontend/src/services/research-storage.js";
import { EUROPE_FOCUS } from "../dashboard/shared/competition-scope.js";

const overview = ["xg", "chancesCreated", "passesAccurate", "duelsWon"];
const none = () => null;

// Mount the comparison with its chart and radar. Count stats reads for the
// players outside the cards to catch rescans on every highlight.
async function comparison(t, { saved = false, size = 3, from = "" } = {}) {
  const { render, act } = await mount(t);
  const element = document.createElement;
  document.createElement = document.createElementNS = (...args) => ({
    ...element(args.at(-1)),
    style: { setProperty() {} },
  });
  const state = {
    open: false,
    reads: 0,
    football: {
      manifest: { seasons: [] },
      data: { teams: [] },
      filters: {},
      client: { id: 1 },
    },
  };
  const profiles = Array.from({ length: 32 }, (_, i) => {
    const stats = Object.fromEntries(
      [...METRIC_PRESETS.overview.keys, "goals", "assists", "fouls"].map(
        (key) => [key, { sum: i, count: 5, minutes: 450 }],
      ),
    );
    return {
      id: "p_" + String(i).padStart(6, "0"),
      role: { group: "M" },
      minutes: 450,
      matches: 5,
      ratios: {},
      get stats() {
        if (i >= size) state.reads++;
        return stats;
      },
    };
  });
  const samples = profiles.slice(0, size).map((profile) => ({
    id: profile.id,
    name: profile.id,
    profile,
    profiles,
    available: [EUROPE_FOCUS[0].id],
    season: "2026/2027",
    scope: { league: "all", from },
  }));
  state.saved = samples;
  state.act = act;
  const Comparison = tree({
    react: {
      ...React,
      createElement(type, props, ...children) {
        if (type === "style") return null;
        if (props?.index === 0 && props?.onRemove) state.first = props;
        if (props?.duel) {
          state.duel = props.duel;
          state.reference = props.reference;
        }
        const axis = props?.["data-radar-axis"];
        if (axis) state.axes.set(axis, props);
        if (props?.style?.["--m"]) state.bars.push(props.style);
        if (props?.["data-comparison-row"])
          state.rows.push(props["data-comparison-row"]);
        if (props?.["data-comparison-rank"])
          state.ranks.push(props["data-comparison-rank"]);
        if (props?.["data-preset"] === "attack") state.attack = props.onClick;
        return React.createElement(type, props, ...children);
      },
    },
    "hooks/FootballContext.jsx": {
      useFootball: () => state.football,
    },
    "hooks/ResearchContext.jsx": {
      useResearch: () => ({
        data: {
          comparison: state.saved,
          settings: { comparisonMetrics: state.selected },
        },
        toggleComparison: (entry) => (state.removed = comparisonKey(entry)),
        update: (apply) => {
          state.saved = apply({ comparison: state.saved }).comparison;
        },
      }),
    },
    "hooks/useAccess.js": { useAccess: () => (state.open ? "open" : "locked") },
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "i18n/tools.js": { useTools: () => ({ tl: String }) },
    "components/PlanGate.jsx": none,
    "components/Icon.jsx": none,
    "services/ballon-dor.js": { usePlayerPower: none },
    "services/resources.js": {
      useResource(key, loader, enabled) {
        if (enabled) state.readKeys.push(key);
        state[key.split(":")[0]] = key;
        return { value: samples };
      },
    },
    "components/UI.jsx": {
      AsyncState: ({ children, resource }) => {
        state.axes = new Map();
        state.rows = [];
        state.bars = [];
        state.ranks = [];
        return children(resource.value);
      },
      Media: none,
      Modal: ({ children }) => children,
    },
    "components/ResearchUI.jsx": {
      MetricInfo: none,
      MetricPicker: (props) => ((state.picker = props), null),
    },
    "components/CompetitionPicker.jsx": { CompetitionPicker: none },
    "components/SeasonSelect.jsx": none,
    "components/SelectPill.jsx": none,
  })("components/PlayerComparison.jsx").default;
  const ids = readDuel(samples.map(({ id }) => id).join(","));
  state.selected = METRIC_PRESETS.overview.keys;
  state.show = async (open, selected = state.selected) => {
    state.selected = selected;
    state.open = open;
    state.football.manifest = {
      ...state.football.manifest,
      depth: open ? "full" : undefined,
    };
    state.readKeys = [];
    await render(
      React.createElement(
        Comparison,
        saved ? { onClose: () => (state.closed = true) } : { ids },
      ),
    );
  };
  state.switchToAttack = () => act(() => state.attack());
  state.pick = (keys) => act(() => state.picker.onChange(keys));
  state.highlight = (key) => act(() => state.axes.get(key).onClick());
  await state.show(false);
  return state;
}

test("all four public highlights change the active axis without rereading peers", async (t) => {
  const view = await comparison(t);
  assert.deepEqual([...view.axes.keys()], overview);
  assert.ok(view.reads > 0);
  const bars = view.bars;
  assert.equal(bars.length, overview.length * 3);
  assert.match(
    view.axes.get("xg")["aria-label"],
    /p_000000 2, p_000001 5, p_000002 8$/,
  );
  const before = view.reads;
  for (const key of overview) {
    await view.highlight(key);
    assert.deepEqual(view.bars, bars);
    assert.deepEqual(
      [...view.axes.keys()].filter((k) => view.axes.get(k)["aria-pressed"]),
      [key],
    );
  }
  const extra = view.reads - before;
  await view.pick(["assists", "xg", "goals"]);
  assert.deepEqual([...view.axes.keys()], ["assists", "xg", "goals"]);
  assert.equal(extra, 0, "peer reads while highlighting");
});

test("comparison axes follow the selection and plan in both directions, including a fully locked selection", async (t) => {
  const view = await comparison(t, { saved: true });
  const custom = ["goals", "fouls", "assists", "xg"];
  await view.show(false, custom);
  assert.deepEqual(view.rows, ["goals", "assists", "xg"]);
  assert.deepEqual([...view.axes.keys()], ["goals", "assists", "xg"]);
  await view.show(true);
  assert.deepEqual([...view.axes.keys()], custom);
  assert.deepEqual(view.rows, custom);
  await view.show(true, ["recoveries", "touchesBox", "fouls"]);
  await view.show(false);
  assert.deepEqual([...view.axes.keys()], [...overview, "goals", "assists"]);
  const before = view.reads;
  await view.highlight("goals");
  const extra = view.reads - before;
  await view.show(true);
  assert.deepEqual(
    [...view.axes.keys()],
    ["recoveries", "touchesBox", "fouls"],
  );
  assert.equal(extra, 0, "peer reads while highlighting the public fallback");
});

test("a pair keeps its distinct overview ranks and totals across plan and preset changes", async (t) => {
  const view = await comparison(t, { size: 2 });
  assert.deepEqual(view.rows, [...overview, "goals", "assists"]);
  assert.deepEqual(view.ranks, [
    "xg",
    "xa",
    "goals",
    "shots",
    "chancesCreated",
    "passesAccurate",
    "duelsWon",
    "dribbles",
  ]);
  assert.equal(view.axes.size, 0);
  await view.show(true);
  assert.ok(view.rows.includes("recoveries"));
  assert.ok(view.ranks.includes("npxg"));
  await view.switchToAttack();
  assert.deepEqual(view.rows, METRIC_PRESETS.attack.keys);
  assert.deepEqual(view.ranks, view.rows);
  await view.show(false);
  assert.deepEqual(view.rows, ["goals", "xg", "shots", "shotsOnTarget"]);
  assert.deepEqual(view.ranks, view.rows);
});

// These transitions require changing the publication or account underneath
// an open page. Exercise both the selected players and their comparison group.
for (const size of [2, 3, 4]) {
  test(`comparison of ${size} keeps only equivalent reads across catalogue changes`, async (t) => {
    const view = await comparison(t, { size });
    const f = view.football;
    const compactReads = { players: true, player: true };
    const catalogue = {
      seasons: [],
      storage: "aws-relational",
      capabilities: { compactReads },
      publicationVersion: "a",
    };
    async function keys(changes = {}, compactMode = true) {
      f.client = { id: f.client.id + 1 };
      f.compactMode = compactMode;
      f.manifest = { ...catalogue, ...changes };
      await view.show(changes.depth === "full");
      assert.equal(
        view.readKeys.length,
        size === 2 && f.manifest.capabilities.compactReads.player ? 2 : 1,
      );
      return view.readKeys;
    }
    const current = await keys();
    assert.deepEqual(await keys(), current);
    for (const change of [
      { publicationVersion: "b" },
      { depth: "full" },
      { explicitPublication: true },
    ]) {
      const updated = await keys(change);
      for (const key of current)
        assert.ok(!updated.includes(key), JSON.stringify(change));
    }
    const noVersion = { publicationVersion: "" };
    assert.notDeepEqual(await keys(noVersion), await keys(noVersion));
    assert.notDeepEqual(await keys({}, false), await keys({}, false));
    const directoryOnly = { capabilities: { compactReads: { players: true } } };
    const directory = await keys(directoryOnly);
    assert.deepEqual(await keys(directoryOnly), directory);
    assert.ok(!current.includes(directory[0]));
  });
}
test("the domestic switch removes the saved entry even when its period is locked", async (t) => {
  const view = await comparison(t, {
    saved: true,
    size: 2,
    from: "2026-10-01",
  });
  const saved = comparisonKey(view.saved[0]);
  await view.act(() => view.duel.quickScope.switchTo(true));
  assert.equal(view.duel.quickScope.domestic, true);
  view.first.onRemove();
  assert.equal(view.removed, saved);
  assert.equal(view.closed, true);
});

test("editing a season after a reorder targets the saved selection and leaves any replacement alone", async (t) => {
  const view = await comparison(t, { saved: true });
  const [a, b] = view.saved;
  view.saved = [b, a];
  view.first.onChange({ season: "2027/2028" });
  assert.deepEqual(view.saved, [b, { ...a, season: "2027/2028" }]);
  view.saved = [b];
  view.first.onChange({ season: "2027/2028" });
  assert.deepEqual(view.saved, [b]);
});

test("unlocking figures asks again for both the comparison and its match log", async (t) => {
  const view = await comparison(t, { saved: true, size: 2 });
  const key = view.comparison,
    log = view["duel-games"];
  await view.show(true);
  assert.notEqual(view.comparison, key);
  assert.notEqual(view["duel-games"], log);
});

test("the card and comparison use the current replacement reference with cached numbers", async (t) => {
  const view = await comparison(t, { saved: true, size: 2 });
  const [a, b] = view.saved;
  for (const replaces of [true, false]) {
    view.saved = [{ ...a, replaces }, b];
    await view.show(false);
    assert.equal(view.first.replaces, replaces);
    assert.equal(view.reference, replaces ? 0 : -1);
  }
});
