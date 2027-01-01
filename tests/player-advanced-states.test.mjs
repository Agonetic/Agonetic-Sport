import test from "node:test";
import assert from "node:assert/strict";
import { React } from "./support/render-component.mjs";
import { mount, tree } from "./support/render-tree.mjs";
import { buildCohorts } from "../dashboard/frontend/src/services/scouting.js";

const stat = (sum) => ({ sum, count: 5, minutes: 450 });
const keeper = (id, values) => ({
  id,
  name: id,
  role: { group: "G" },
  minutes: 450,
  matches: 5,
  stats: values
    ? {
        saves: stat(50),
        goalsPrevented: stat(values.reduce((a, b) => a + b, 0)),
      }
    : {},
  ratios: {},
  rows: values?.map((goalsPrevented, i) => ({
    matchId: "m" + i,
    date: "2026-03-0" + (i + 1),
    minutes: 90,
    goalsPrevented,
    saves: 10,
  })),
});
const cohorts = buildCohorts(
  Array.from({ length: 30 }, (_, i) =>
    keeper("keeper" + i, [0, 0, 0, 0, i - 15]),
  ),
);
const empty = () => null;
const identity = (value) => value;
const notice = "player.overview.noRankable";

async function show(t, values) {
  const { render, act } = await mount(t);
  const history = [],
    labels = [],
    shown = [],
    choices = {};
  const td = (key) => {
    labels.push(key);
    return key;
  };
  const choice = ({ label, onChange }) => {
    choices[label] = onChange;
    return null;
  };
  const Stats = tree({
    "next/link": (props) => {
      if (props.title && !props.title.endsWith(" · 10")) history.push(props);
      return null;
    },
    "hooks/FootballContext.jsx": {
      useFootballData: () => ({ href: (_, { id }) => id }),
    },
    "i18n/I18nProvider.jsx": {
      useI18n: () => ({ t: identity, td, lang: "en", locale: "en" }),
    },
    "i18n/glossary-client.js": { useGlossary: empty },
    "i18n/engine.js": { formatOrdinal: String },
    "i18n/domain.js": { localizeMetricLabel: identity },
    "i18n/details-client.js": {
      formatLocalizedNumber: String,
      formatShortIsoDate: String,
      localizePlayerFamily: identity,
      localizeRoleProfile: identity,
    },
    "services/glossary.js": { explain: empty },
    "services/metric-descriptions.js": {},
    "components/UI.jsx": { Segments: choice },
    "components/SelectPill.jsx": choice,
    "components/Hint.jsx": { Hint: empty },
    "components/RankingDialog.jsx": { RankingTrigger: empty },
    "components/PlayerScoutCharts.jsx": {
      ToneLegend: empty,
      PercentileBadge: empty,
      PercentileBar: empty,
      toneClass: empty,
      DistributionStrip: ({ metric }) => {
        shown.push(metric.key);
        return null;
      },
    },
  })("components/PlayerAdvancedStats.jsx").default;
  await render(
    React.createElement(Stats, {
      profile: keeper("selected", values),
      cohorts,
      minMinutes: 450,
    }),
  );
  const select = (name, value) => {
    labels.length = shown.length = 0;
    return act(() => choices[name](value));
  };
  return { history, labels, shown, select };
}

for (const values of [
  [-1, 0, 0, -1, 0],
  [-4, -3, -1, -2, -5],
  [0, 0, 0, 0, 0],
  [1, -2, 0, -1, 2],
])
  test(
    "goals prevented keep a signed linked history for " + values,
    async (t) => {
      const { history } = await show(t, values);
      assert.deepEqual(
        history.map((link) => link.href),
        ["m0", "m1", "m2", "m3", "m4"],
      );
      assert.deepEqual(
        history
          .filter((link) => link["data-lead"])
          .map((link) => link.title.split(" · ")[1])
          .map(Number)
          .sort((a, b) => b - a),
        [...values].sort((a, b) => b - a).slice(0, 2),
      );
      const bars = history.map(({ style }) => [
        parseFloat(style["--base"] || 0),
        parseFloat(style["--h"]),
      ]);
      for (const [bottom, height] of bars)
        assert.ok(bottom >= 0 && height > 0 && bottom + height <= 100.00001);
      if (values.some((v) => v > 0)) {
        const [[positive], [negative, depth], [zero, tick]] = bars;
        assert.equal(positive, zero);
        assert.ok(negative < zero && depth > tick);
        assert.equal(negative + depth, zero + tick);
      }
    },
  );

for (const view of ["telemetry", "distribution"])
  test(
    view + " explains missing observations even when enough peers played",
    async (t) => {
      const { labels, select } = await show(t);
      await select("player.adv.viewAria", view);
      assert.ok(labels.includes(notice));
    },
  );

test("the metric family selector stays usable after an empty distribution", async (t) => {
  const { labels, shown, select } = await show(t, [-1, 0, 0, -1, 0]);
  await select("player.adv.viewAria", "distribution");
  await select("player.adv.familyAria", "passing");
  assert.ok(labels.includes(notice));
  assert.deepEqual(shown, []);
  await select("player.adv.familyAria", "keeper");
  assert.deepEqual(shown, ["saves", "goalsPrevented"]);
  assert.ok(!labels.includes(notice));
});
