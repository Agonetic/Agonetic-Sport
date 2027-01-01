import test from "node:test";
import assert from "node:assert/strict";
import { tree } from "./support/render-tree.mjs";
import { defaultI18nStub } from "./support/render-component.mjs";
import { openPage } from "./support/drive-component.mjs";
import { reviewShots } from "../dashboard/frontend/src/services/match-summary.js";

const empty = () => null;
const load = tree({
  "next/link": empty,
  "i18n/I18nProvider.jsx": defaultI18nStub,
  "hooks/useMatchSection.js": (m, family) => ({ data: family === "momentum" ? { points: m.pressure } : { events: [] } }),
  "hooks/useMatchPlayerStats.js": () => ({ data: [] }),
  "hooks/FootballContext.jsx": { useFootballData: () => ({}) },
  "hooks/useBoxWidth.js": () => [null, 710],
  "components/HomeCommon.jsx": { clubLabel: String, shotMinute: (s) => s.minute },
  "components/MatchSections.jsx": {}, "components/UI.jsx": {}, "components/Hint.jsx": {},
  "components/MatchSummaryBoard.jsx": {}, "components/MatchSummaryTimeline.jsx": empty,
  "components/MatchShotMap.jsx": empty, "components/MatchMomentum.jsx": empty,
  "components/MatchWinProbability.jsx": { spreadChips: (positions) => positions },
  "components/Icon.jsx": empty,
});
const { default: Summary } = load("components/MatchSummary.jsx");
const { MatchStory } = load("components/MatchSummaryTrends.jsx");
const { Periods } = load("components/MatchSummaryShots.jsx");

const read = ([first, second]) => reviewShots({
  home: { id: "h", name: "Home", score: 0 }, away: { id: "a", name: "Away", score: 0 },
  shots: [first, second].map((s, i) => ({
    id: "s" + i, teamId: "h", x: 95, y: 34, minute: i ? 60 : 12,
    period: i ? "SecondHalf" : "FirstHalf", ...s,
  })),
  pressure: [{ minute: 10, value: 18 }, { minute: 15, value: -10 }],
});

test("An incomplete source cannot replace a whole-match xG curve even after a selection", async (t) => {
  const page = openPage(t);
  const review = read([{ xg: 0.2, vegaXg: 0.3 }, { xg: 0.6, vegaXg: 0.4 }]);
  const summary = await page.mount(Summary, { review });
  const story = () => summary.find((e) => e.type === MatchStory).props;
  const plot = await page.mount(MatchStory, story());
  const choose = (value) => plot.fire((e) => e.type === "select", "onChange", { target: { value } });
  await choose("xg");
  assert.equal(story().windowed.timeline.total.home, 0.8);
  const partial = read([{ xg: 0.2, vegaXg: 0.3 }, { xg: null, vegaXg: 0.4 }]);
  await summary.render({ review: partial });
  await plot.render(story());
  assert.equal(story().windowed.timeline.total.home, 0.7);
  assert.equal(story().windowed.rows[0].xg, 0.2, "individual source reading remains available");
  assert.doesNotMatch(plot.html(), /option value="xg"/);
  assert.match(plot.html(), /option value="vega"/);
  await choose("momentum");
  await choose("vega");
  assert.equal(story().windowed.timeline.events.length, 2);
  await summary.render({ review: read([{ xg: 0.2 }, {}]) });
  await plot.render(story());
  assert.match(plot.html(), /data-plot="momentum"/);
  assert.doesNotMatch(plot.html(), /option value="xg"/);
});

test("An unmeasured second half leaves a working way back to all momentum samples", async (t) => {
  const page = openPage(t);
  const summary = await page.mount(Summary, { review: read([{}, {}]) });
  const story = () => summary.find((e) => e.type === MatchStory).props;
  const plot = await page.mount(MatchStory, story());
  async function pick(period) {
    const choices = plot.find((e) => e.type === Periods);
    assert.ok(choices);
    const controls = await page.mount(Periods, choices.props);
    await controls.fire((e) => e.props["data-period"] === period);
    await plot.render(story());
  }
  assert.match(plot.html(), /data-plot="momentum"/);
  await pick("SecondHalf");
  assert.doesNotMatch(plot.html(), /data-plot=/);
  await pick("all");
  assert.match(plot.html(), /data-plot="momentum"/);
});

test("A refreshed review without period controls reverts to the whole match", async (t) => {
  const page = openPage(t);
  const summary = await page.mount(Summary, { review: read([{}, {}]) });
  const story = () => summary.find((e) => e.type === MatchStory).props;
  const controls = await page.mount(Periods, story());
  await controls.fire((e) => e.props["data-period"] === "SecondHalf");
  assert.equal(story().period, "SecondHalf");
  await summary.render({ review: read([{}, { minute: null, period: null }]) });
  assert.equal(story().periods.length, 0);
  assert.equal(story().period, "all");
  assert.equal(story().windowed.rows.length, 2);
});
