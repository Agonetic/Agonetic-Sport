import assert from "node:assert/strict";
import test from "node:test";
import { openPage } from "./support/drive-component.mjs";
import { React, compile, src } from "./support/render-component.mjs";

const scouting = await src("services/scouting.js");
const { buildCohorts, roleAssessments, rankMetric, SCOUT_METRICS } = scouting;
const details = [];
const metricReads = [];
const stubs = {
  "../hooks/useAccess.js": { useAccess: () => "open" },
  "../services/public-half.js": await src("services/public-half.js"),
  "../services/metric-descriptions.js": { describeMetric: () => null },
  "../services/glossary.js": { explain: () => null },
  "./ClubScoutUI.jsx": { clubStyles: {} },
  react: React,
  "../hooks/FootballContext.jsx": { useFootball: () => ({ href: (_, { duel }) => duel }) },
  "../hooks/usePreviousSeason.js": () => ({}),
  "../services/format.js": await src("services/format.js"),
  "../services/player-cohort.js": await src("services/player-cohort.js"),
  "../services/scouting.js": {
    ...scouting,
    advancedMetric(profile, key, cohorts) {
      metricReads.push([profile.id, key]);
      return scouting.advancedMetric(profile, key, cohorts);
    },
    roleAssessments(profile, cohorts) {
      details.push(profile.id);
      return roleAssessments(profile, cohorts);
    },
  },
  "../services/season-player.js": await src("services/season-player.js"),
};
const { default: Overview, PlayerScoutCompare, PlayerScoutStats, scoutFamilies } = await compile(
  "components/PlayerScoutOverview.jsx",
  new Proxy(stubs, {
    has: (own, name) => name in own || !name.startsWith("../i18n/"),
    get: (own, name) => own[name] ?? {},
  }),
);

const subtab = ({ props }) => props.items?.[0]?.[0] === "performance";
// Inspect the data passed to the bars, before the screen rounds each role.
const bars = (tab) =>
  tab
    .all(({ props }) => Array.isArray(props.items?.[0]?.keys))
    .map(({ props }) => props.items);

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

test("the overview distinguishes rates per 90 from a ratio of 48 completed passes out of 60", async (t) => {
  const players = Array.from({ length: 30 }, (_, i) => player(i, "D"));
  const profile = players[0];
  Object.assign(profile.ratios.passAccuracy, { numerator: 48, denominator: 60 });
  const tab = await openPage(t).mount(Overview, { profile, cohorts: buildCohorts(players), ready: true });
  const { items } = tab.find(({ props }) => props.size === 440).props;
  const accuracy = items.find(item => item.key === "passAccuracy");
  assert.equal(accuracy.value, 80);
  assert.equal(accuracy.per90, false);
  assert.equal(items.find(item => item.key === "passesAccurate").per90, true);
});

test("unranked scores do not read any peer's statistics", async (t) => {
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
  const tab = await openPage(t).mount(Overview, {
    profile,
    cohorts,
    ready: true,
  });
  await tab.fire(subtab, "onChange", "role");
  assert.deepEqual(bars(tab), []);
  assert.equal(reads, 0);
});

test("only the selected player needs a breakdown, reused across detail tabs", async (t) => {
  const players = Array.from({ length: 80 }, (_, i) => player(i, "M"));
  const cohorts = buildCohorts(players);
  details.length = 0;
  const tab = await openPage(t).mount(Overview, {
    profile: players[7],
    cohorts,
    ready: true,
  });
  await tab.fire(subtab, "onChange", "role");
  const first = bars(tab);
  assert.equal(first.length, 2);
  await tab.fire(subtab, "onChange", "info");
  await tab.fire(subtab, "onChange", "role");
  assert.deepEqual(bars(tab), first);
  await tab.render({ profile: players[8], cohorts, ready: true });
  assert.notDeepEqual(bars(tab), first);
  assert.deepEqual(details, [7, 8]);
});

test("switching details leaves the chart and the season alone until their inputs change", async (t) => {
  const players = Array.from({ length: 60 }, (_, i) => player(i, "D"));
  const profile = players[7];
  let dates = 0;
  profile.rows = ["a", "b", "c"].map((matchId, i) => ({
    matchId,
    get date() {
      dates++;
      return i ? "2026-02-02" : "2026-01-01";
    },
  }));
  const cohorts = buildCohorts(players);
  const props = { profile, cohorts, ready: true };
  const tab = await openPage(t).mount(Overview, props);
  const selected = () => tab.find(({ props }) => props.onActual)?.props.chosen;
  const wheel = () => tab.find(({ props }) => props.size === 440)?.props;
  const initial = wheel();
  assert.equal(selected(), "b");
  assert.equal(initial.cohort, 60);
  const lookups = t.mock.method(cohorts.groups, "get");
  dates = 0;
  for (const view of ["role", "info", "performance"]) {
    await tab.fire(subtab, "onChange", view);
    assert.equal(selected(), "b");
    assert.deepEqual(wheel().items, initial.items);
  }
  lookups.mock.restore();
  assert.deepEqual({ dates, groups: lookups.mock.callCount() }, { dates: 0, groups: 0 });

  await tab.render({ ...props, chosen: "a" });
  assert.equal(selected(), "a");
  const smaller = buildCohorts(players.slice(0, 40));
  await tab.render({ ...props, cohorts: smaller, chosen: "missing" });
  assert.equal(selected(), "b");
  assert.equal(wheel().cohort, 40);
  assert.notDeepEqual(wheel().items, initial.items);
  await tab.render({ ...props, profile: players[1] });
  assert.equal(selected(), undefined);
  assert.notDeepEqual(wheel().items, initial.items);
  const first = { peers: 32, ranks: [{ key: "tackles", value: 4, percentile: 57 }] };
  await tab.render({ ...props, first, ready: false });
  assert.equal(wheel().cohort, 32);
  assert.equal(wheel().items[0].percentile, 57);
  await tab.render({ ...props, first });
  assert.deepEqual(wheel().items, initial.items);
  await tab.render({ ...props, cohorts: buildCohorts(players, 451) });
  assert.equal(wheel(), undefined);
});

test("ranking families only reads percentiles for the other players", async (t) => {
  const players = Array.from({ length: 60 }, (_, i) => player(i, "D"));
  const cohorts = buildCohorts(players);
  const summaries = t.mock.method(stubs["../services/scouting.js"], "rankMetric");
  const tab = await openPage(t).mount(Overview, { profile: players[0], cohorts, ready: true });
  await tab.fire(subtab, "onChange", "role");
  assert.ok(bars(tab)[1].some((item) => item.of === players.length));
  assert.equal(summaries.mock.calls.filter(({ arguments: [p] }) => p !== players[0]).length, 0);
});

test("every role and family keeps its score, order, ties and eligible total", async (t) => {
  const page = openPage(t);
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
    const tab = await page.mount(Overview, {
      profile: players[0],
      cohorts,
      ready: true,
    });
    await tab.fire(subtab, "onChange", "role");
    for (const profile of [players[0], players[8], player(99, group)]) {
      await tab.render({ profile, cohorts, ready: true });
      const shown = bars(tab);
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

test("the comparison opens on the closest peer without rebuilding role weights for every player", async (t) => {
  const members = Array.from({ length: 80 }, (_, i) => ({
    ...player(i, "M"),
    name: "Player " + i,
    teams: ["Team"],
  }));
  const cohorts = buildCohorts(members);
  const target = members[7];
  const best = roleAssessments(target, cohorts)[0];
  const peers = members.filter((p) => p !== target).map((p) => ({
    id: p.id,
    value: roleAssessments(p, cohorts).find((item) => item.id === best.id).value,
  })).filter((p) => p.value !== null);
  const distance = (p) => Math.abs(p.value - best.value);
  const first = peers.sort((a, b) => distance(a) - distance(b))[0];
  const keys = scouting.ROLE_PROFILES.find((role) => role.id === best.id).keys;
  const weights = t.mock.fn(keys.map.bind(keys));
  Object.defineProperty(keys, "map", { value: weights, configurable: true });
  t.after(() => delete keys.map);
  const tab = await openPage(t).mount(PlayerScoutCompare, {
    profile: target, cohorts, ready: true,
  });
  const links = tab.all(({ props }) => props.className === "ps-duel");
  assert.deepEqual(links.map(({ props }) => props.href), [target.id + "," + first.id]);
  assert.ok(weights.mock.callCount() <= 1, "role weights rebuilt " + weights.mock.callCount() + " times");
});

test("opening a comparison uses the sorted distribution instead of rereading it per axis", async (t) => {
  const members = Array.from({ length: 1024 }, (_, i) => ({
    ...player(i, "M"), name: "Player " + i, teams: ["Team"],
  }));
  const counts = t.mock.method(Object, "entries");
  const cohorts = buildCohorts(members);
  counts.mock.restore();
  const values = cohorts.groups.get("M").distributions;
  let reads = 0;
  values.goals = new Proxy(values.goals, {
    get(target, key) {
      if (typeof key === "string" && /^\d+$/.test(key)) reads++;
      return target[key];
    },
  });
  const tab = await openPage(t).mount(PlayerScoutCompare, {
    profile: members[3], cohorts, ready: true,
  });
  assert.equal(tab.all(({ props }) => props.className === "ps-duel").length, 1);
  const enumerations = counts.mock.calls.filter(({ arguments: [object] }) => object === SCOUT_METRICS).length;
  assert.ok(enumerations <= 1 && reads < members.length,
    "metric lists " + enumerations + ", goals read " + reads);
});

test("the comparison radar draws the same percentiles without computing detailed tables", async (t) => {
  const members = Array.from({ length: 60 }, (_, i) => ({
    ...player(i, "D"), name: "Player " + i, teams: ["Team"],
  }));
  const cohorts = buildCohorts(members);
  metricReads.length = 0;
  const tab = await openPage(t).mount(PlayerScoutCompare, {
    profile: members[3], cohorts, ready: true,
  });
  const chart = tab.all(({ props }) => props.axes && props.series)[0].props;
  assert.equal(chart.series.length, 2);
  assert.ok(chart.axes.length >= 3);
  for (const { name, values } of chart.series) {
    const peer = members.find((p) => p.name === name);
    const expected = chart.axes.map(({ key }) =>
      [key, scouting.advancedMetric(peer, key, cohorts).percentile]);
    assert.deepEqual(values, Object.fromEntries(expected));
  }
  assert.equal(metricReads.length, 0, "a radar only uses percentiles");
});

test("the table and its heading share each displayed metric", async (t) => {
  const members = Array.from({ length: 60 }, (_, i) => player(i, "D"));
  const cohorts = buildCohorts(members);
  metricReads.length = 0;
  const tab = await openPage(t).mount(PlayerScoutStats, {
    profile: members[3], cohorts, ready: true, mode: "per90",
  });
  const keys = scoutFamilies("D").flatMap((f) => f.keys);
  assert.equal(tab.all(({ type, props }) => type === "th" && props.scope === "row").length, keys.length);
  assert.equal(metricReads.length, keys.length, "each rank should be computed only once");
});
