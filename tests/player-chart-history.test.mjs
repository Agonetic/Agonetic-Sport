import test from "node:test";
import assert from "node:assert/strict";
import { openPage } from "./support/drive-component.mjs";
import { React, renderToStaticMarkup, resolveI18nStub } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";
import { advancedMetric, buildCohorts } from "../dashboard/frontend/src/services/scouting.js";

const h = React.createElement;
const draw = (component, props) => renderToStaticMarkup(h(component, props));
function label(key, vars) {
  if (key === "player.injuries.summary") return vars.absences + " " + vars.weeks + vars.missed;
  return vars?.count == null ? key : key + " " + vars.count;
}
const panel = {
  clientWidth: 500,
  clientHeight: 176,
  getBoundingClientRect: () => ({ left: 0, top: 0, width: 500 }),
};
let read;
const load = tree({
  "i18n/I18nProvider.jsx": { useI18n: () => ({ lang: "en", locale: "en-GB", t: label, td: label }) },
  "i18n/details-client.js": resolveI18nStub("../i18n/details-client.js"),
  "services/resources.js": { useResource: () => read },
  "components/Hint.jsx": { Term: ({ children }) => children },
  "components/UI.jsx": { Skeleton: ({ label }) => label, Grade: () => null, Media: () => null },
  "components/PhoneFold.jsx": {},
  "components/PlayerContextCompare.jsx": { RestComparison: () => null },
  "components/CompetitionPicker.jsx": {},
  "hooks/FootballContext.jsx": { useFootball: () => ({ href: () => "#" }) },
  "services/compact-reads.js": { compactScope() {}, directoryScopeIds() {} },
  "services/player-form.js": { usePlayerForm: () => read },
  "next/link": ({ children }) => children,
  react: { ...React, useRef: () => React.useRef(panel) },
});
const { CalendarColumns, DistributionStrip, InjuryTimeline, LineChart, PercentilePizza, PositionsPitch } = load(
  "components/PlayerScoutCharts.jsx",
);
const { injuryRows } = load("services/player-availability.js");
const { matchLoad, LOAD_WINDOW_DAYS, SHORT_REST_DAYS } = load("services/profile-blocks.js");
const { VegaIndexHistory, PlayerInjuries } = load("components/PlayerCareerCards.jsx");

test("a first failed history read can be retried, and later failures keep the last ranking", async (t) => {
  let retried = 0;
  read = { error: "HTTP 500", retry: () => retried++ };
  const chart = await openPage(t).mount(VegaIndexHistory, { id: "p_1" });
  assert.match(chart.html(), /errors.loadFailed/);
  assert.doesNotMatch(chart.html(), /player.vegaHist.none/);
  await chart.fire((el) => el.type === "button");
  assert.equal(retried, 1);
  read = { value: null };
  await chart.render({ id: "p_1" });
  assert.match(chart.html(), /player.vegaHist.none/);
  read.value = [{ season: "2023/2024", score: 53 }];
  await chart.render({ id: "p_1" });
  assert.match(chart.html(), /player.vegaHist.oneSeason/);
  read.error = "HTTP 500";
  read.value.push({ season: "2024/2025", score: 55 });
  await chart.render({ id: "p_1" });
  assert.match(chart.html(), /player.vegaHist.aria/);
  assert.doesNotMatch(chart.html(), /errors.loadFailed/);
});

test("a tied cohort has a single centered label and still admits an outlying player", () => {
  const peers = Array.from({ length: 30 }, (_, id) => ({
    id,
    role: { group: "D" },
    minutes: 1080,
    matches: 12,
    ratios: {},
    stats: { shots: { sum: 0, minutes: 1080, count: 12 } },
  }));
  const metric = advancedMetric(peers[0], "shots", buildCohorts(peers));
  assert.equal(metric.percentile, 50);
  const tied = draw(DistributionStrip, { metric });
  assert.doesNotMatch(tied, /NaN|Infinity|P10|P90/);
  assert.match(tied, /stripMarker" style="left:50%/);
  assert.match(tied, /width:calc\(50% - 50%\)/);
  assert.match(tied, /left:50%">player.chart.medShort/);
  const outside = draw(DistributionStrip, { metric: { ...metric, value: 1 } });
  assert.match(outside, /stripMedian" style="left:0%/);
  assert.match(outside, /stripMarker" style="left:100%/);
});

test("an absence on June 30 stays visible through the next July 1 boundary", () => {
  for (const [start, days] of [
    ["2024-06-30", 366],
    ["2025-06-30", 365],
  ]) {
    const injuries = injuryRows([{ start, end: start }], new Date("2025-08-01"));
    const html = draw(InjuryTimeline, { seasons: [injuries[0].season], injuries });
    assert.match(html, /player.chart.injuryBarAria/);
    assert.ok(html.includes(`left:min(${((days - 1) / days) * 100}%`));
    assert.ok(html.includes(`width:max(6px, ${(1 / days) * 100}%`));
  }
});

test("absence labels stay with their own rows and an unknown missed count stays absent", () => {
  read = {
    value: [
      { kind: "illness" },
      { start: "2023-08-01", end: "2023-08-08", kind: "suspension", matchesMissed: 2 },
      { start: "2023-10-01", end: "2023-10-03", kind: "injury" },
    ],
  };
  const html = draw(PlayerInjuries, { id: "p_1" });
  assert.match(html, /absence.reason.suspension.*absence.reason.injury/);
  assert.doesNotMatch(html, /absence.reason.illness|player.return.missed/);
  assert.match(html, /player.injuries.recorded_other 2/);
  read.value[2].matchesMissed = 1;
  assert.match(draw(PlayerInjuries, { id: "p_1" }), / · player.return.missed_other 3/);
});

function rows(days) {
  return days.map((day, i) => ({
    matchId: i,
    date: new Date(Date.UTC(2025, 6, day)).toISOString(),
    minutes: 60,
    starter: [true, false, null][i],
  }));
}
const season = (days) => matchLoad(rows(days));
function calendar(load) {
  return {
    games: load.games,
    windowDays: LOAD_WINDOW_DAYS,
    shortRest: SHORT_REST_DAYS,
    tickLabel: String,
    tip: (g) => g.date,
  };
}

test("the 28-day shading clips at the plot edge and excludes games exactly four weeks ago", async (t) => {
  const page = await openPage(t).mount(CalendarColumns, calendar(season([1, 8, 15])));
  const window = () => page.find((el) => el.props.className === "calendarWindow").props;
  assert.equal(window().x, 30);
  assert.equal(window().width, 466);
  assert.match(page.html(), /player.tile.daysShort 28/);
  await page.render(calendar(season([1, 8, 36])));
  assert.equal(window().x, 30 + (466 * 9.5) / 39);
  assert.deepEqual(
    page.all((el) => el.props["data-match"]).map((el) => el.props["data-recent"]),
    ["false", "false", "true"],
  );
});

test("equal minutes with unknown, starter and substitute status have distinct bars and accessible labels", async (t) => {
  const Physical = load("components/PlayerPhysical.jsx").default;
  read = {};
  const data = rows([1, 8, 15]);
  assert.match(draw(Physical, { rows: data }), /swatchColumnUnknown.*absence.unknown/);
  assert.doesNotMatch(draw(Physical, { rows: data.slice(0, 2) }), /swatchColumnUnknown/);
  const matches = matchLoad(data);
  assert.equal(matches.starts, null);
  const page = await openPage(t).mount(CalendarColumns, calendar(matches));
  const bars = page.all((el) => el.props["data-match"]).map((el) => el.props);
  assert.equal(new Set(bars.map((b) => b.className)).size, 3);
  assert.match(bars[0]["aria-label"], /player.phys.starter/);
  assert.match(bars[1]["aria-label"], /player.phys.sub/);
  assert.match(bars[2]["aria-label"], /unknown/i);
  await page.fire((el) => el.props["data-starter"] === "", "onFocus", { currentTarget: panel });
  assert.match(page.html(), /tooltip"[^>]*>2025-07-15/);
});

test("the per-90 caption is reserved for player rates, not accuracy or club averages", async (t) => {
  const items = [
    { key: "accuracy", label: "Accuracy", value: 80, unit: "%", decimals: 1, per90: false },
    { key: "xg", label: "Club xG", value: 1.7, signed: true, decimals: 2 },
    { key: "shots", label: "Shots", value: 1.2, decimals: 2, per90: true },
  ];
  const page = await openPage(t).mount(PercentilePizza, { items, size: 440, grow: 1 });
  for (const [i, caption] of [
    "player.chart.value<b>80.0%",
    "player.chart.value<b>+1.70",
    "player.chart.valPer90<b>1.20",
  ].entries()) {
    await page.fire((el) => el.key === items[i].key && el.type === "g", "onFocus", { currentTarget: panel });
    assert.ok(page.html().includes(caption), caption);
  }
});

test("extra time and unusually low grades remain inside the sparkline, including the endpoint", () => {
  const Form = load("components/PlayerFormTrends.jsx").default;
  for (const [trend, values, y] of [
    ["minutes", [0, 90], 3],
    ["minutes", [90, 120], 3],
    ["down", [90, 5], 27],
  ]) {
    read = {
      value: {
        [trend]: [{ id: "p_1", name: "A", minutes: values, grades: values, delta: trend === "down" ? -12 : 5 }],
      },
    };
    const html = draw(Form, { trend });
    const end = html.match(/<circle[^>]*cy="([^"]+)"/);
    assert.equal(Number(end[1]), y);
    if (trend === "down") assert.match(html, /−1.2/);
  }
});

test("position shares include time in unrecognized positions and keep a rounded zero", () => {
  const positions = [{ code: "D", label: "D", x: 24, y: 50, minutes: 1 }];
  const html = draw(PositionsPitch, { positions, total: 450 });
  assert.match(html, /<b title="D">D<\/b><span>0%/);
  assert.doesNotMatch(html, /NaN|Infinity/);
});

test("explicit x ticks stay optional, a sole tick is centered, and sparse labels keep the last match", async (t) => {
  const points = [1, 3, 5, 8].map((x) => ({ x, y: x }));
  let picked;
  const props = {
    width: 612,
    domain: [0, 10],
    points,
    ticks: [],
    labelEvery: 2,
    xValue: (p) => p.x,
    tip: (p) => p.x,
    onPick: (p) => (picked = p),
  };
  const page = await openPage(t).mount(LineChart, props);
  const labels = () => page.all((el) => el.type === "text").map((el) => [el.props.children, el.props.textAnchor]);
  assert.deepEqual(labels(), [
    [1, "start"],
    [5, "middle"],
    [8, "end"],
  ]);
  await page.fire((el) => el.type === "rect", "onClick", {
    type: "click",
    clientX: 116,
    currentTarget: { ownerSVGElement: { getBoundingClientRect: () => ({ left: 0, width: 612 }) } },
  });
  assert.equal(picked, points[0]);
  await page.render({ ...props, xTicks: [{ label: "date", value: 5 }] });
  assert.deepEqual(labels(), [["date", "middle"]]);
  await page.render({ ...props, xTicks: [] });
  assert.deepEqual(labels(), []);
});
