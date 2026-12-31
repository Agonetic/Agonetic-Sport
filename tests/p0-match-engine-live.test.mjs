// TDD test for GH #402 / VI-210 (forecasts.js withLive Opta second_yellow dedup & stoppage normalization).
import { test } from "node:test";
import assert from "node:assert/strict";
import { probabilityLines, withLive } from "../dashboard/frontend/src/services/forecasts.js";
import { liveBody } from "../backend/api/src/live.mjs";
import { liveShootout } from "../dashboard/frontend/src/services/match-live.js";

test("ME-2a/2b: forecasts.js withLive handles Opta second_yellow (deduped) and 90+4 stoppage without false extra time", () => {
  const inplayModel = { profile: [0.13, 0.14, 0.18, 0.16, 0.16, 0.16, 0.07], down: 0.6, up: 1.7, ahead: 0.85, behind: 1.15 };
  const base = { match: "m_aaaaa1", status: "not_started", rates: { home: 1.5, away: 1.2 }, inplay: inplayModel, rho: -0.03, points: [], events: [] };
  const match = { home: { id: "t_1" }, away: { id: "t_2" } };
  const live = {
    status: "finished",
    period: "second_half",
    minute: 95,
    score: { home: 1, away: 0 },
    families: { events: "live" },
    events: [
      { type: "second_yellow", period: "second_half", minute: 60, minuteAdded: 0, teamId: "t_2", playerId: "p_9" },
      { type: "red_card", period: "second_half", minute: 60, minuteAdded: 0, teamId: "t_2", playerId: "p_9" },
      { type: "second_yellow", period: "second_half", minute: 70, minuteAdded: 0, teamId: "t_1", playerId: "p_3" },
      { type: "goal", period: "second_half", minute: 94, minuteAdded: 0, teamId: "t_1", playerId: "p_1" },
    ],
  };
  const out = withLive(base, live, match);
  assert.equal(out.extraTime, undefined);
  assert.equal(out.points.length, 91);
  assert.equal(out.events.filter((e) => e.kind === "red").length, 2);
  const goal = out.events.find((e) => e.kind === "goal");
  assert.deepEqual([goal.minute, goal.added], [90, 4]);
});

const match = { home: { id: "t_aaaaa1" }, away: { id: "t_aaaaa2" } };
function read(events, extra = {}) {
  const state = {
    match: "m_aaaaa1", status: "in_play", minute: 71, period: "second_half",
    home_team: match.home.id, away_team: match.away.id, home_score: 0, away_score: 0,
    revision: 3, expires_at: 1_900_000_000, core_families: [], ...extra,
  };
  const rows = events.map((e, i) => ({
    seq: i + 1, revision: 3, team_id: match.away.id, minute: 60, period: state.period, ...e,
  }));
  const live = liveBody(state, rows, []);
  const inplay = { profile: [0.13, 0.14, 0.18, 0.16, 0.16, 0.16, 0.07], down: 0.6, up: 1.7, ahead: 0.9, behind: 1.1 };
  const chart = withLive({ status: "not_started", rates: { home: 1.4, away: 1.2 }, inplay, rho: -0.03 }, live, match);
  return { live, chart };
}

test("two dismissals in the same minute affect the whole live curve", () => {
  const red = { event_type: "red_card" };
  const caution = { event_type: "second_yellow" };
  const first = { ...red, player_id: "p_aaaaa1" };
  const second = { ...red, player_id: "p_aaaaa2" };
  const { chart } = read([first, second]);
  assert.equal(chart.events.length, 2);
  assert.equal(chart.points[69].home, read([first, { ...second, minute: 61 }]).chart.points[69].home);
  assert.ok(chart.points[69].home > read([first]).chart.points[69].home);
  assert.equal(read([red, red]).chart.events.length, 2);
  assert.equal(read([red, caution, red]).chart.events.length, 2);
  const secondYellow = { ...caution, player_id: first.player_id };
  assert.equal(read([first, secondYellow]).chart.events.length, 1);
  assert.equal(read([secondYellow, first, red]).chart.events.length, 2);
  assert.equal(read([red, secondYellow, first]).chart.events.length, 2);
  assert.equal(read([caution, first]).chart.events.length, 1);
});

test("the shootout stays visible when its total cannot be determined", () => {
  const scored = { event_type: "penalty_goal" };
  const unknown = { ...scored, team_id: null };
  for (const [events, explicit, expected] of [
    [[scored, unknown], {}, null],
    [[{ event_type: "yellow_card" }], {}, null],
    [[{ event_type: "missed_penalty" }], {}, [0, 0]],
    [[scored, { ...unknown, is_cancelled: true }], {}, [0, 1]],
    [[scored, unknown], { home_penalty_score: 3, away_penalty_score: 2 }, [3, 2]],
  ]) {
    const { live, chart } = read(events, { period: "penalties", minute: 120, ...explicit });
    assert.deepEqual(live.penalties, expected && { home: expected[0], away: expected[1] });
    assert.deepEqual(chart.penalties, expected);
    assert.equal(probabilityLines(chart).shootout, true);
    assert.equal(chart.points.at(-1).draw, 1);
    assert.equal(liveShootout(live, match).score, expected?.join("–") ?? "—");
  }
});
