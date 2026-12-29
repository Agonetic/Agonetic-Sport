// A match just ended, its advanced figures not there yet: a plan that opens them says so instead of hiding the topics
// (docs/FAILURE_MODES_MISSING_DATA.md: asked again 2, then 12 hours after the match).
import test from "node:test";
import assert from "node:assert/strict";
import { React, compile, renderToStaticMarkup } from "./support/render-component.mjs";
import * as tabs from "../dashboard/frontend/src/services/match-tabs.js";

const NOW = Date.parse("2026-12-28T22:00:00Z");
const ended = (hours, more = {}) => ({ id: "m_aaaaaa", status: "finished", timeUtc: new Date(NOW - hours * 3600e3).toISOString(), home: { id: "a" }, away: { id: "b" }, ...more });

test("LA-1 the figures of a match are awaited while they are still asked for", () => {
  assert.equal(tabs.figuresAwaited(ended(2), NOW), true);
  assert.equal(tabs.figuresAwaited(ended(15), NOW), true);
  assert.equal(tabs.figuresAwaited(ended(17), NOW), false);
  assert.equal(tabs.figuresAwaited(ended(1, { status: "in_play" }), NOW), false);
  assert.equal(tabs.figuresAwaited(ended(2, { timeUtc: null }), NOW), false);
  assert.equal(tabs.figuresAwaited({ ...ended(2), timeUtc: null, time_utc: ended(2).timeUtc }, NOW), true);
});

async function analysis(match, { access = "open", teams = null, error, loading = false } = {}) {
  let result;
  const { default: useMatchAnalysis } = await compile("hooks/useMatchAnalysis.js", {
    "./useAccess.js": { useAccess: () => access },
    "./useMatchSection.js": { __esModule: true, default: () => ({ loading: false, data: null, read: { value: null } }) },
    "./useMatchTeams.js": { __esModule: true, default: () => ({ loading, data: teams && { teams }, read: { value: loading ? undefined : null, error } }) },
    "../services/match-summary.js": { replayShots: () => null, sharedActivity: () => null },
    "../services/plan-access.js": { paywallMode: () => "on" },
    "../services/match-tabs.js": { ...tabs, teamStatsByPeriod: () => ({}), styleGroups: () => null, figuresAwaited: (m) => tabs.figuresAwaited(m, NOW) },
  });
  renderToStaticMarkup(React.createElement(() => { result = useMatchAnalysis(match, { rows: [] }); return null; }));
  return [Boolean(result.sold), Boolean(result.awaited), Boolean(result.lacking)];
}

test("LA-2 the topics stay, with the reason, for a plan that opens them", async () => {
  assert.deepEqual(await analysis(ended(3)), [true, true, false]);
  assert.deepEqual(await analysis(ended(3), { loading: true }), [false, false, false]);
  assert.deepEqual(await analysis(ended(3), { error: "HTTP_500" }), [true, false, false]);
  assert.deepEqual(await analysis(ended(3), { teams: [{ team: { id: "a" } }] }), [true, false, false]);
});

test("LA-3 without the plan nothing is announced", async () => {
  assert.deepEqual(await analysis(ended(3), { access: "locked" }), [false, false, false]);
});

test("LA-4 once nobody asks for them any more, the match says that they are not available, with or without a plan", async () => {
  for (const access of ["open", "locked"]) {
    assert.deepEqual(await analysis(ended(40), { access }), [false, false, true]);
    assert.deepEqual((await analysis(ended(40), { access, teams: [{ team: { id: "a" } }] }))[2], false);
    assert.deepEqual((await analysis(ended(40), { access, loading: true }))[2], false, "not answered yet");
    assert.deepEqual((await analysis(ended(40), { access, error: "HTTP_500" }))[2], false, "a failed read proves nothing");
    assert.deepEqual((await analysis(ended(40, { status: "canceled" }), { access }))[2], false);
  }
  assert.deepEqual((await analysis(ended(40), { access: "pending" }))[2], false, "the plan is not known yet");
});
