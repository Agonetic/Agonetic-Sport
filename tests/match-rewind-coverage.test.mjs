import test from "node:test";
import assert from "node:assert/strict";
import { React, compile, defaultI18nContext as fr } from "./support/render-component.mjs";
import { openPage } from "./support/drive-component.mjs";
import { reviewShots, shotTotals } from "../dashboard/frontend/src/services/match-summary.js";
import { matchPhases } from "../dashboard/frontend/src/services/match-phases.js";
import * as lens from "../dashboard/frontend/src/services/match-lens.js";

const { default: Rewind } = await compile("components/MatchRewind.jsx", {
  "./HomeCommon.jsx": { clubLabel: String },
  "../../../shared/inplay.js": { minuteOutcome: () => [0.2, 0.3, 0.5] },
  "../services/forecasts.js": { shareTriplet: () => ({ home: "20%", draw: "30%", away: "50%" }) },
  "../services/match-lens.js": lens,
  "../services/match-summary.js": { shotTotals },
  "./MatchPhases.jsx": {
    useEventWindows(match, rows) {
      const action = { id: "s", side: match.shots[0].isOwnGoal ? "away" : "home", name: "Alex", period: 1,
        x: 91, y: 33, at: 600, kind: "shot", goal: true, seq: 0, chain: 1 };
      return { data: matchPhases({ actions: [action] }, rows) };
    },
  },
  "./MatchLens.jsx": { Momentum: () => null },
  "./match-studio-styles.js": {}, "./match-lens-styles.js": {}, "./match-summary-styles.js": {}, "./UI.jsx": {},
});

async function load(t, home, away, ownGoal = false) {
  const page = openPage(t);
  document.querySelector = () => null;
  const match = {
    home: { id: "h", name: "Home", score: home }, away: { id: "a", name: "Away", score: away },
    shots: [{ id: "s", teamId: ownGoal ? "a" : "h", isOwnGoal: ownGoal, isGoal: true, playerName: "Alex", minute: 10, period: "FirstHalf" }],
  };
  const review = reviewShots(match, fr.t, fr.td);
  const past = { inplay: { profile: {} }, rates: { home: 1, away: 1 } };
  const chart = await page.mount(Rewind, { match, review, past });
  return {
    ...chart,
    score: () => chart.html().match(/data-score-now="">([^<]+)</)[1],
    seek: (value) => chart.fire((e) => e.type === "input", "onChange", { target: { value } }),
  };
}

for (const [h, a] of [[2, 0], [0, 1]]) {
  test("Rewind with one home goal and an official " + h + "–" + a + " withholds the running score and its forecast", async (t) => {
    const chart = await load(t, h, a);
    assert.equal(chart.score(), "0–0");
    await chart.seek(20);
    assert.match(chart.html(), /Alex/);
    assert.equal(chart.score(), "—");
    assert.doesNotMatch(chart.html(), /20%/);
    await chart.seek(90);
    assert.equal(chart.score(), h + "–" + a);
  });
}

test("Rewind uses the recorded beneficiary for a reconciled own goal", async (t) => {
  const chart = await load(t, 1, 0, true);
  await chart.seek(20);
  assert.equal(chart.score(), "1–0");
  assert.match(chart.html(), /20%/);
});

test("Rewind offers to play again on reaching the end without a manual pause", async (t) => {
  const chart = await load(t, 1, 0);
  const transport = (e) => e.props["data-jump"] === 0;
  const label = () => chart.find(transport).props["aria-label"];
  await chart.seek(89);
  assert.equal(chart.score(), "1–0");
  t.mock.timers.enable({ apis: ["setTimeout"] });
  await chart.fire(transport);
  assert.equal(label(), fr.td("match.mx.pause"));
  await React.act(() => t.mock.timers.tick(1100));
  assert.equal(chart.find((e) => e.type === "input").props.value, 90);
  assert.equal(label(), fr.td("match.mx.play"));
  await chart.fire(transport);
  assert.equal(chart.score(), "0–0");
  assert.equal(label(), fr.td("match.mx.pause"));
});
