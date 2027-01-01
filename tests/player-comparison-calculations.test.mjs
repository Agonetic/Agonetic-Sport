import test from "node:test";
import assert from "node:assert/strict";
import { openPage } from "./support/drive-component.mjs";
import { React, compile, src } from "./support/render-component.mjs";

const scouting = await src("services/scouting.js");

function group(position, goals, minutes = 450) {
  const matches = minutes / 90;
  return Array.from({ length: 32 }, (_, i) => ({
    id: position + i,
    matches,
    minutes,
    role: { group: position },
    stats: {
      goals: { sum: goals, count: matches, minutes },
      fouls: { sum: i, count: matches, minutes },
    },
    ratios: {},
  }));
}

const sample = (profiles, i) => ({
  profiles,
  profile: profiles[i],
  id: profiles[i].id,
  name: profiles[i].id,
  available: [],
});

// Drive the chart in the real React root so its memoized work survives a redraw.
async function comparison(t, samples) {
  const page = openPage(t);
  const calls = { builds: 0, medians: 0 };
  let ranks = 0;
  const AsyncState = () => null;
  const stubs = {
    react: React,
    "../services/scouting.js": {
      ...scouting,
      rankMetric(...args) {
        ranks++;
        return scouting.rankMetric(...args);
      },
      buildCohorts(...args) {
        calls.builds++;
        return scouting.buildCohorts(...args);
      },
      median(values) {
        calls.medians++;
        return scouting.median(values);
      },
    },
    "../services/format.js": await src("services/format.js"),
    "../services/research-storage.js": await src(
      "services/research-storage.js",
    ),
    "../services/resources.js": { useResource: () => ({}) },
    "../hooks/FootballContext.jsx": {
      useFootball: () => ({
        manifest: { seasons: [] },
        filters: {},
        client: { id: 1 },
      }),
    },
    "./UI.jsx": { AsyncState },
    "../services/public-half.js": await src("services/public-half.js"),
    "../hooks/useAccess.js": { useAccess: () => "open", useDepth: () => ({ open: true, depth: "" }) },
  };
  const nothing = new Proxy(
    {},
    { get: (_, key) => (key === "__esModule" ? true : () => null) },
  );
  const { default: Comparison } = await compile(
    "components/PlayerComparison.jsx",
    new Proxy(stubs, {
      has: (own, name) => name in own || !name.startsWith("../i18n/"),
      get: (own, name) => own[name] ?? nothing,
    }),
  );
  const parent = await page.mount(Comparison, {
    ids: samples.map((s) => s.id),
  });
  const chart = parent
    .find(({ type }) => type === AsyncState)
    .props.children(samples);
  let props = {
    ...chart.props,
    keys: ["goals", "fouls", "xg"],
    basis: "total",
    minMinutes: 450,
  };
  const board = await page.mount(chart.type, props);
  return {
    calls,
    ranks: () => ranks,
    board,
    draw(patch) {
      props = { ...props, ...patch };
      return board.render(props);
    },
    markers: () =>
      board
        .all(({ props }) => props.style?.["--m"])
        .map(({ props }) => props.style["--m"]),
  };
}

test("a highlight or median toggle never rebuilds the peers or scans them again", async (t) => {
  const profiles = group("M", 10);
  const { draw, markers, board, calls } = await comparison(
    t,
    [0, 1, 2].map((i) => sample(profiles, i)),
  );
  const initial = { ...calls },
    before = markers();
  assert.ok(board.has(({ type }) => type === "u"));
  await draw({ active: "goals", withMedian: false });
  assert.equal(
    board.has(({ type }) => type === "u"),
    false,
  );
  assert.deepEqual(
    markers(),
    before,
    "the hidden median still sets the bar scale",
  );
  await draw({ active: "xg", withMedian: true });
  assert.deepEqual(calls, initial);
  assert.deepEqual(calls, { builds: 1, medians: 3 });
});

test("sharing stops at a different role or sample and follows changes in the chart", async (t) => {
  const profiles = [...group("M", 10), ...group("D", 20, 900)],
    other = group("M", 30);
  const samples = [
    sample(profiles, 0),
    sample(profiles, 1),
    sample(profiles, 32),
    sample(other, 2),
  ];
  const { draw, markers, calls, board } = await comparison(t, samples);
  const widths = (values) =>
    values.map((v) => (100 * v) / (Math.max(...values) * 1.1) + "%");
  assert.deepEqual(markers().slice(0, 4), widths([10, 10, 20, 30]));
  assert.deepEqual(calls, { builds: 2, medians: 9 });
  await draw({ keys: ["fouls", "goals", "xg"] });
  assert.deepEqual(markers().slice(4, 8), widths([10, 10, 20, 30]));
  await draw({ basis: "per90" });
  assert.deepEqual(markers().slice(4, 8), widths([2, 2, 2, 6]));
  await draw({ minMinutes: 901 });
  assert.equal(
    board.has(({ type }) => type === "u"),
    false,
  );
  await draw({
    minMinutes: 450,
    samples: [...samples.slice(0, 3), sample(group("M", 5), 2)],
  });
  assert.deepEqual(markers().slice(4, 8), widths([2, 2, 2, 1]));
  await draw({ basis: "centiles" });
  const radar = board.find(({ props }) => props.centiles);
  assert.deepEqual(radar.props.centiles[0], { goals: 50, fouls: 98, xg: null });
  assert.equal(board.all(({ type }) => type === "u").length, 12);
});

test("the two-player board has no table medians to calculate", async (t) => {
  const profiles = group("M", 10);
  const { calls, draw, board } = await comparison(t, [
    sample(profiles, 0),
    sample(profiles, 1),
  ]);
  await draw({ active: "goals" });
  assert.equal(calls.medians, 0);
  const { rows, rank } = board.find(({ props }) => props.rows).props;
  assert.equal(rows[0].best, -1);
  assert.equal(rows[1].best, 0);
  assert.equal(rows[1].gap, 1);
  assert.deepEqual(rows[1].counts, [5, 5]);
  assert.equal(rank(0, "fouls"), 98);
});

test("the leader and gap follow the same decimal rounding as the displayed comparison", async (t) => {
  const profiles = group("M", 0);
  profiles[0].stats.xg = { sum: 1.005, count: 5, minutes: 450 };
  profiles[1].stats.xg = { sum: 1, count: 5, minutes: 450 };
  profiles[0].stats.goals = { sum: 3, count: 40, minutes: 3600 };
  profiles[1].stats.goals = { sum: 2, count: 29, minutes: 2610 };
  const { board, draw } = await comparison(t, [sample(profiles, 0), sample(profiles, 1)]);
  const check = (key) => {
    const row = board.find(({ props }) => props.rows).props.rows.find(row => row.key === key);
    assert.equal(row.best, 0);
    assert.ok(Math.abs(row.gap - 0.01) < 1e-10);
  };
  check("xg");
  await draw({ basis: "perMatch" });
  check("goals");
});

test("reference differences use the same visible precision as the leader gap", async t => {
  const players = group("M", 0);
  [27, 40, 30].forEach((count, i) => { players[i].stats.goals = { sum: [2, 3, 0][i], count, minutes: count * 90 }; });
  const { board, draw } = await comparison(t, [0, 1, 2].map(i => sample(players, i)));
  await draw({ basis: "perMatch", keys: ["goals"], reference: 0 });
  const deltas = () => board.all(({ type, props }) =>
    type === "span" && ["+", "−"].includes(props.children?.[0])
  ).map(({ props }) => props.children.join("").replace(",", "."));
  assert.deepEqual(deltas(), ["+0.01", "−0.07"]);
  await draw({ reference: 1 });
  assert.deepEqual(deltas(), ["−0.01", "−0.08"]);
});

test("signed goals prevented keep bars and measured medians inside the scale", async (t) => {
  const profiles = group("G", 0);
  profiles.forEach((p, i) => { p.stats.goalsPrevented = { sum: i ? -2 : -3, count: 5, minutes: 450 }; });
  const { board, draw } = await comparison(t, [0,1,2].map(i => sample(profiles, i)));
  await draw({ keys:["goalsPrevented"] });
  const bars = board.all(({ props }) => props.style?.["--m"]).map(({ props }) => props.style);
  assert.equal(bars.length, 3);
  for (const style of bars) for (const prop of ["--w", "--m"]) {
    const value = parseFloat(style[prop]);
    assert.ok(0 <= value && value <= 100, String(value));
  }
  assert.ok(parseFloat(bars[0]["--w"]) < parseFloat(bars[1]["--w"]));
  assert.equal(bars[1]["--w"], bars[0]["--m"]);
});

test("choosing a radar axis reuses the visible players’ ranks, but a new group changes them", async (t) => {
  const profiles = group("M", 10);
  const { board, ranks, draw } = await comparison(
    t,
    [0, 1, 2].map((i) => sample(profiles, i)),
  );
  const radar = () => board.find(({ props }) => props.centiles).props;
  const first = ranks();
  const values = structuredClone(radar().centiles);
  await draw({ active: "goals" });
  assert.equal(radar().active, "goals");
  await draw({ active: "fouls" });
  assert.equal(radar().active, "fouls");
  assert.deepEqual(radar().centiles, values);
  assert.equal(ranks(), first, "only the highlight changed");
  await draw({ minMinutes: 901 });
  assert.equal(radar().centiles[0].goals, null);
  await draw({ minMinutes: 450, keys: ["xg", "fouls", "goals"] });
  assert.deepEqual(radar().centiles[0], { xg: null, fouls: 98, goals: 50 });
});

test("duel highlights reuse ranks outside the totals, including a fresh public selection", async (t) => {
  const profiles = group("M", 10);
  const { board, ranks, draw } = await comparison(t, [
    sample(profiles, 0),
    sample(profiles, 1),
  ]);
  const duel = () => board.find(({ props }) => props.rows).props;
  await draw({ keys: ["goals"], active: "goals" });
  assert.equal(duel().rows.length, 1);
  assert.equal(duel().rank(0, "fouls"), 98);
  assert.equal(duel().rank(0, "xg"), null);
  const first = ranks();
  await draw({ keys: ["goals"], active: "fouls" });
  assert.equal(duel().active, "fouls");
  assert.equal(duel().rank(0, "fouls"), 98);
  assert.equal(duel().rank(0, "xg"), null);
  assert.equal(ranks(), first);
  await draw({ minMinutes: 901 });
  assert.equal(duel().rank(0, "fouls"), null);
});
