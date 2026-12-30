import assert from "node:assert/strict";
import test from "node:test";
import {
  buildCohorts,
  SCOUT_METRICS,
} from "../dashboard/frontend/src/services/scouting.js";
import { seasonMetric } from "../dashboard/frontend/src/services/season-player.js";
import { defaultI18nStub } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";

function dialog(measure = seasonMetric) {
  return tree({
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "hooks/FootballContext.jsx": {
      useFootballData: () => ({ href: (path, { id }) => path + "?id=" + id }),
    },
    "components/RankingDialog.jsx": { RankingDialog: () => null },
    "components/SettingsPicker.jsx": {},
    "services/scouting.js": { SCOUT_METRICS },
    "services/season-player.js": { seasonMetric: measure },
    "hooks/useAccess.js": { useAccess: () => "open" },
    "components/PlanGate.jsx": { PlanPill: () => null },
  })("components/PlayerRanking.jsx").PlayerRankingDialog;
}

function peer(sum, id) {
  const stat = { sum, count: 5, minutes: 450 };
  return {
    id: String(id),
    name: "Player " + id,
    role: { group: "M" },
    matches: 5,
    minutes: 450,
    stats: { goals: stat, fouls: stat },
    ratios: {},
  };
}

test("ties keep their order and the rank of the first, even at zero or when lower is better", () => {
  const players = [10, "10", -0, 0, 1.001, 1.002].map(peer);
  const cohorts = buildCohorts([
    ...players,
    { ...peer(20, 6), role: { group: "D" } },
    { ...peer(20, 7), matches: 6 },
    { ...peer(20, 8), minutes: 451 },
    { ...peer(20, 9), stats: {} },
  ]);
  const render = dialog();
  for (const [metricKey, ids] of [
    ["goals", ["0", "1", "5", "4", "2", "3"]],
    ["fouls", ["2", "3", "4", "5", "0", "1"]],
  ]) {
    const { rows, selfId } = render({
      cohorts,
      profile: players[1],
      metricKey,
    }).props;
    assert.equal(selfId, "1");
    assert.deepEqual(
      rows.map((r) => r.id),
      ids,
    );
    assert.deepEqual(
      rows.map((r) => r.rank),
      [1, 1, 3, 4, 5, 5],
    );
    assert.deepEqual(
      rows.map((r) => r.centile),
      [83, 83, 58, 42, 17, 17],
    );
    assert.equal(
      rows[2].value,
      rows[3].value,
      "rank by the exact value before rounding",
    );
    assert.deepEqual(
      rows.map((r) => r.href),
      ids.map((id) => "/joueurs/?id=" + id),
    );
  }
});

test("missing and partial ratios leave the selected player out, even with no peers", () => {
  const ratio = (numerator, denominator) => ({
    ...peer(0, numerator),
    ratios: {
      passAccuracy: { numerator, denominator, count: 5, minutes: 450 },
    },
  });
  const profile = ratio(0, 0);
  const partial = { ...ratio(3, 4), minutes: 900 };
  const render = dialog();
  const ranking = (players) =>
    render({
      cohorts: buildCohorts(players),
      profile,
      metricKey: "passAccuracy",
    }).props;
  assert.deepEqual(ranking([]).rows, []);
  assert.deepEqual(ranking([profile, partial]).rows, []);
  const { rows, selfId } = ranking([
    profile,
    partial,
    ratio(1, 2),
    ratio(2, 4),
  ]);
  assert.equal(selfId, profile.id);
  assert.deepEqual(
    rows.map(({ id, rank, centile }) => [id, rank, centile]),
    [
      ["1", 1, 50],
      ["2", 1, 50],
    ],
  );
});

test("non-finite results keep strict comparisons even when NaN interrupts the sort", () => {
  const players = [2, "invalid", 3, Infinity, 2, -Infinity, 4].map(peer);
  const cohorts = buildCohorts(players);
  const render = dialog();
  for (const metricKey of ["goals", "fouls"]) {
    const { rows } = render({ cohorts, profile: players[0], metricKey }).props;
    const values = players.map(
      (p) => seasonMetric(p, metricKey, "per90").value,
    );
    for (const { id, rank, centile } of rows) {
      const value = values[id];
      const better = values.filter((x) =>
        metricKey === "fouls" ? x < value : x > value,
      );
      assert.equal(rank, 1 + better.length);
      if (!Number.isFinite(value)) assert.equal(centile, null);
    }
    assert.equal(rows.length, players.length);
  }
});

test("opening a full ranking does not scan every peer again for each row", () => {
  const players = Array.from({ length: 512 }, (_, i) => peer((i * 43) % 97, i));
  const cohorts = buildCohorts(players);
  let reads = 0;
  const render = dialog((...args) => {
    const metric = seasonMetric(...args);
    return {
      ...metric,
      get value() {
        reads++;
        return metric.value;
      },
    };
  });
  const { rows } = render({
    cohorts,
    profile: players[0],
    metricKey: "goals",
  }).props;
  assert.equal(rows.length, players.length);
  // Allow the sort, coverage checks and formatting, independent of machine speed.
  assert.ok(
    reads < players.length * 64,
    `${reads} metric reads for ${rows.length} peers`,
  );
});
