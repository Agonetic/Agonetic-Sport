import assert from "node:assert/strict";
import test from "node:test";
import {
  probabilityLines,
  withLive,
} from "../dashboard/frontend/src/services/forecasts.js";
import { liveFeed } from "../dashboard/frontend/src/services/match-live.js";
import { matchTimeline } from "../dashboard/frontend/src/services/match-gaps.js";
import { boardExtraTime } from "../dashboard/frontend/src/services/match-board.js";
import { gameStates } from "../dashboard/frontend/src/services/club-game-states.js";
import { playerPlayingTime } from "../dashboard/frontend/src/services/player-playing-time.js";

const match = {
  id: "m_decide",
  status: "finished",
  date: "2025-02-01",
  leagueId: "cup",
  home: { id: "H", score: 2 },
  away: { id: "A", score: 3 },
};
const base = {
  status: "not_started",
  inplay: {
    profile: [0.13, 0.14, 0.18, 0.16, 0.16, 0.16, 0.07],
    down: 0.6,
    up: 1.7,
    ahead: 0.9,
    behind: 1.1,
  },
  rates: { home: 1.6, away: 1.1 },
  points: [],
};
const live = {
  status: "in_play",
  period: "penalties",
  score: { home: 2, away: 3 },
  penalties: { home: 4, away: 5 },
  events: ["H", "A", "A", "H", "A"].map((teamId, seq) => ({
    teamId,
    seq,
    period: "second_half",
    minute: 70 + seq,
    type: "goal",
  })),
};
const markers = (value) =>
  liveFeed(value, match)
    .map((e) => e.marker)
    .filter(Boolean);

test("direct shoot-out in a second leg keeps the return score and the kicks through the final and replay", () => {
  for (const status of ["in_play", "finished"]) {
    const data = { ...live, status };
    const next = withLive(
      { ...base, extraTime: true, penalties: [1, 2] },
      data,
      match,
    );
    const chart = probabilityLines(next);
    assert.deepEqual(
      [chart.span, chart.extra, chart.penalties, chart.end.score],
      [90, false, [4, 5], [2, 3]],
    );
    assert.ok(markers(data).includes("penalties"));
    assert.ok(!markers(data).includes("extra_time"));
    assert.deepEqual(
      probabilityLines({ ...next, status: "finished", extraTime: false })
        .penalties,
      [4, 5],
    );
  }
});

test("a previous shoot-out does not survive retraction of the only penalty event", () => {
  const data = {
    ...live,
    period: "second_half",
    minute: 90,
    penalties: null,
    events: [
      ...live.events,
      {
        period: "penalties",
        type: "penalty_goal",
        cancelled: true,
        teamId: "H",
        minute: 90,
      },
    ],
  };
  const chart = probabilityLines(
    withLive({ ...base, extraTime: true, penalties: [4, 5] }, data, match),
  );
  assert.deepEqual([chart.extra, chart.penalties], [false, null]);
  assert.ok(!markers(data).includes("penalties"));
});

test("a long interruption without a phase does not create an extra half or count an unconfirmed goal", () => {
  for (const period of [null, "second_half"]) {
    const data = {
      ...live,
      period: null,
      minute: 90,
      status: "finished",
      penalties: null,
      events: [
        ...live.events,
        { period, minute: 117, type: "yellow_card", teamId: "H", seq: 7 },
      ],
    };
    assert.ok(!markers(data).includes("extra_time"));
    const rows = [
      ...data.events.map((e) => ({
        event_type: e.type,
        team_id: e.teamId,
        minute: e.minute,
        period: e.period,
      })),
      { event_type: "goal", minute: 117, team_id: "H", period },
    ];
    const result = matchTimeline(rows, match);
    assert.equal(result.extraTime, false);
    assert.equal(result.rows.at(-1).score, null);
  }
});

test("an explicit extra period is visible even without goals or when the final already counts them", () => {
  const events = live.events.map((e) => ({
    event_type: e.type,
    team_id: e.teamId,
    minute: e.minute,
    period: e.period,
  }));
  for (const kind of ["yellowcard", "goal"]) {
    for (const period of ["ExtraTime", "extra_time", "ExtraFirstHalf"]) {
      const sheet = [
        ...events.slice(0, kind === "goal" ? -1 : undefined),
        { event_type: kind, minute: 98, period, team_id: "A" },
      ];
      const timeline = matchTimeline(sheet, match);
      assert.equal(timeline.extraTime, true);
      assert.equal(timeline.rows.at(-1).extra, true);
      assert.equal(boardExtraTime({ timeline }, [], null), true);
    }
  }
});

test("a goal at the start of extra time does not change the score at 90 minutes", () => {
  const data = {
    ...live,
    status: "finished",
    score: { home: 2, away: 1 },
    period: "extra_time",
    penalties: null,
    events: [
      { type: "goal", period: "first_half", minute: 24, teamId: "A" },
      { type: "goal", period: "second_half", minute: 94, teamId: "H" },
      { type: "goal", period: "extra_time", minute: 90, teamId: "H" },
    ],
  };
  const chart = probabilityLines(withLive(base, data, match));
  assert.deepEqual(chart.series[90].score, [1, 1]);
  assert.deepEqual(chart.series[91].score, [2, 1]);
  assert.deepEqual(
    chart.goals.slice(1).map((g) => g.label),
    ["1–1", "2–1"],
  );
});

test("the club calculation recognises both spellings of extra time", () => {
  for (const period of ["extra_time", "ExtraTime", "ExtraSecondHalf"]) {
    const row = {
      gf: 1,
      ga: 0,
      points: 3,
      result: "V",
      match: { shots: [{ isGoal: true, teamId: "H", minute: 107, period }] },
    };
    assert.deepEqual(gameStates([row], "H").minutes, {
      lead: 13,
      level: 107,
      behind: 0,
    });
  }
});

test("a player available in both halves gets 90 minutes of possible play before direct penalties", () => {
  const appearance = [{ matchId: match.id, teamId: "H", minutes: 90 }];
  const game = { ...match, penaltyScore: [4, 5] };
  assert.equal(
    playerPlayingTime({ matches: [game] }, appearance, "H").totalMinutes,
    90,
  );
  assert.equal(
    playerPlayingTime(
      { matches: [{ ...game, scoreEt: [2, 3] }] },
      appearance,
      "H",
    ).totalMinutes,
    120,
  );
});

test("a late report neither proves another period nor overrides a published final on its own", () => {
  for (const [minute, period] of [
    [94, null],
    [117, "SecondHalf"],
  ]) {
    const sheet = [
      { event_type: "goal", minute: 30, team_id: "H", period: "FirstHalf" },
      { event_type: "goal", minute, team_id: "A", period },
    ];
    const result = matchTimeline(sheet, {
      home: { id: "H", score: 1 },
      away: { id: "A", score: 0 },
    });
    assert.equal(result.extraTime, false);
    assert.equal(result.rows.at(-1).score, null);
  }
});
