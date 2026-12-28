import assert from "node:assert/strict";
import test from "node:test";
import { React, compile, src } from "./support/render-component.mjs";

const scouting = await src("services/scouting.js");
const { buildCohorts, roleAssessments, rankMetric, SCOUT_METRICS } = scouting;
const stubs = {
  "./ClubScoutUI.jsx": { clubStyles: {} },
  react: {
    ...React,
    useMemo: (read) => read(),
    useState: (initial) => [initial === "performance" ? "role" : initial],
  },
  "../services/scouting.js": scouting,
  "../services/season-player.js": await src("services/season-player.js"),
};
const { default: Overview, scoutFamilies } = await compile(
  "components/PlayerScoutOverview.jsx",
  new Proxy(stubs, {
    has: (own, name) => name in own || !name.startsWith("../i18n/"),
    get: (own, name) => own[name] ?? {},
  }),
);

// Inspect the data passed to the bars, before the screen rounds each role.
function bars(node) {
  if (!node?.props) return [];
  const { items, children } = node.props;
  if (Array.isArray(items?.[0]?.keys)) return [items];
  return React.Children.toArray(children).flatMap(bars);
}

function player(i, group) {
  const stats = {},
    ratios = {};
  for (const [j, key] of Object.keys(SCOUT_METRICS).entries()) {
    const n = (i * (j + 1)) % 13;
    stats[key] = { sum: n, count: 5, minutes: 450 };
    ratios[key] = { numerator: n, denominator: 13, count: 5, minutes: 450 };
  }
  return {
    id: i,
    matches: 5,
    minutes: 450,
    role: { group },
    stats,
    ratios,
    rows: [],
  };
}

test("unranked scores do not read any peer's statistics", () => {
  const players = Array.from({ length: 80 }, (_, i) => player(i, "M"));
  const cohorts = buildCohorts(players);
  let reads = 0;
  for (const peer of players) {
    const stats = peer.stats;
    Object.defineProperty(peer, "stats", {
      get() {
        reads++;
        return stats;
      },
    });
  }
  const profile = { ...player(100, "M"), minutes: 449 };
  assert.deepEqual(bars(Overview({ profile, cohorts, ready: true })), []);
  assert.equal(reads, 0);
});

test("every role and family keeps its score, order, ties and eligible total", () => {
  for (const group of ["G", "D", "M", "O", "F"]) {
    const players = Array.from({ length: 48 }, (_, i) => player(i, group));
    // Missing measures exclude a role, but a family can use its remaining ones.
    delete players[0].stats.tackles;
    players[1].ratios.passAccuracy.denominator = 0;
    players[2].stats.goals.minutes = 440;
    players[3].stats.touches.count = 4;
    players[4].minutes = 449;
    players[5].matches = 0;
    players[6].role.group = "other";
    players[7].id = players[8].id;
    const cohorts = buildCohorts(players);
    const peers = cohorts.groups.get(group).profiles;
    const scores = (profile) => [
      roleAssessments(profile, cohorts),
      scoutFamilies(group).map((section) => {
        const values = section.keys
          .map((key) =>
            scouting.displayMetricPercentile(
              key,
              rankMetric(profile, key, cohorts).percentile,
            ),
          )
          .filter((x) => x != null);
        const value = values.length
          ? Math.round(values.reduce((a, b) => a + b, 0) / values.length)
          : null;
        return { ...section, label: section.title, value };
      }),
    ];
    const all = peers.map(scores);
    for (const profile of [players[0], players[8], player(99, group)]) {
      const shown = bars(Overview({ profile, cohorts, ready: true }));
      const own = scores(profile);
      assert.equal(shown.length, 2);
      for (const [kind, items] of own.entries()) {
        const ranked = items.map((item) => {
          if (item.value == null) return item;
          const values = all
            .flatMap((other, i) =>
              peers[i].id === profile.id
                ? []
                : [other[kind].find((entry) => entry.id === item.id).value],
            )
            .filter((x) => x != null);
          return {
            ...item,
            rank: 1 + values.filter((x) => x > item.value).length,
            of: 1 + values.length,
          };
        });
        assert.deepEqual(
          shown[kind].map(({ termLabel, displayLabel, ...rest }) => rest),
          ranked,
        );
      }
    }
  }
});
