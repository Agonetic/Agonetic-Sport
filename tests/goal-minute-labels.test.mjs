// The minute of a goal or a shot as every page writes it: the one being played, added time as « 45+1 », and a label that holds
// without a scorer (docs/audits/2026-12-30/FAILURE_MODES_GOAL_MINUTES.md). The API gives the minute being played; the raw
// actions give the clock, 16:27, which is in the 17th minute.
import assert from "node:assert/strict";
import test from "node:test";
import * as format from "../dashboard/frontend/src/services/format.js";
import * as clock from "../dashboard/frontend/src/services/match-clock.js";
import * as lens from "../dashboard/frontend/src/services/match-lens.js";
import * as summary from "../dashboard/frontend/src/services/match-summary.js";
import * as threat from "../dashboard/frontend/src/services/threat-map.js";
import { scoutingGames } from "../dashboard/frontend/src/services/player-scouting.js";
import { compile, React, renderToStaticMarkup } from "./support/render-component.mjs";

const none = new Proxy({}, { get: (_, name) => (name === "__esModule" ? true : () => null) });
const inside = ({ children }) => React.createElement("div", null, children);
const { lastName } = await compile("components/HomeCommon.jsx", {
  "../services/format.js": format, "../services/fixtures.js": none, "../services/match-clock.js": clock, "../services/club-names.js": none,
});
const HomeCommon = { clubLabel: (name) => name, lastName };
const team = (id, score) => ({ id, name: id, score });

test("GL1: a goal without a scorer keeps its label on the match's clock", async () => {
  const goal = (id, minute, playerName) => ({ id, minute, period: "SecondHalf", teamId: "t_h", playerName, xg: 0.3, isGoal: true });
  const match = { id: "m_1", home: team("t_h", 3), away: team("t_a", 0), shots: [goal("a", 50, "Kylian Test"), goal("b", 60, null), goal("c", 70)] };
  const { MatchStory } = await compile("components/MatchSummaryTrends.jsx", {
    "../hooks/useMatchSection.js": () => ({ data: { events: [], points: [] } }), "../hooks/useBoxWidth.js": () => [null, 710],
    "../services/match-momentum.js": { momentumPanels: () => [] }, "../services/match-summary.js": summary, "../services/match-clock.js": clock,
    "../services/forecasts.js": { shareTriplet: (home, draw, away) => ({ home, draw, away }) }, "../services/format.js": { number: String },
    "./HomeCommon.jsx": HomeCommon, "./MatchWinProbability.jsx": { __esModule: true, default: () => null, spreadChips: (at) => at },
    "./MatchMomentum.jsx": () => null, "./Hint.jsx": none, "./Icon.jsx": () => null, "./UI.jsx": none,
    "./MatchSummaryShots.jsx": { minute: (row) => `${clock.minuteOf(row)}′`, scoringSide: (row) => row.side, Periods: () => null },
  });
  const review = summary.reviewShots(match), windowed = summary.shotWindow(review, "all");
  const html = renderToStaticMarkup(React.createElement(MatchStory, {
    match, chart: null, windowed, active: windowed.rows[0], pick: () => {}, periods: review.periods, period: "all", change: () => {},
    mode: "xg", setMode: () => {}, hasVega: false, hasRaw: true, goalChanges: new Map(),
  }));
  // The score's stops, then the shots themselves.
  assert.deepEqual([...html.matchAll(/<title>(.*?)<\/title>/g)].map((m) => m[1]),
    ["50′ · Kylian Test", "60′", "70′", "50′ · Kylian Test · But · 0.3 xG", "60′ · But · 0.3 xG", "70′ · But · 0.3 xG"]);
  assert.doesNotMatch(html, /undefined|null/);
});

test("GL2: a goal's card on the Board writes added time as the rest of the page, and a dash for an unknown scorer", async (t) => {
  // This file leaves React to Next's own compiler.
  globalThis.React = React;
  t.after(() => delete globalThis.React);
  const { GoalMoves } = await compile("components/MatchBoardBall.jsx", {
    "../services/ball-track.js": none, "../services/match-clock.js": clock, "./UI.jsx": none, "./HomeCommon.jsx": HomeCommon, "./MatchBoard.module.css": {},
  });
  const leg = { at: 1, kind: "shot", from: { x: 1, y: 1 }, to: { x: 2, y: 2 } };
  const move = (id, row) => ({ id, side: "home", legs: [leg], passes: 1, seconds: 1, row: { playerId: null, score: "1–0", ...row } });
  const html = renderToStaticMarkup(React.createElement(GoalMoves, {
    match: { home: team("t_h", 1) }, number: String, w: String, photo: () => null, onPlay: () => {},
    moves: [
      move("a", { player: "Kylian Test", minute: 17, period: "FirstHalf" }), move("b", { player: null, minute: 47, period: "FirstHalf" }),
      move("c", { minute: 90, minuteAdded: 3, period: "SecondHalf" }),
    ],
  }));
  assert.deepEqual([...html.matchAll(/<strong>(.*?)<\/strong>/g)].map((m) => m[1]), ["Test", "—", "—"]);
  assert.deepEqual([null, undefined, "", "Kylian  Test "].map(lastName), ["", "", "", "Test"]);
  assert.deepEqual([...html.matchAll(/<small>(.*?)<\/small>/g)].map((m) => m[1]), ["17′ · 1–0", "45+2′ · 1–0", "90+3′ · 1–0"]);
});

// Shots at 16:27 and 45:30 of the first half, 45:20 of the second: the 17th minute, 45+1, the 46th.
const CLOCKS = [[1, 987], [1, 2730], [2, 2720]];
const step = ([period, at], seq) => ({ seq, id: `s${seq}`, chain: seq, kind: "shot", side: "home", period, at, name: `P${seq}`, x: 90, y: 50, goal: true, ok: true });

test("GL3: an attack's minute alone is the one being played, beside a clock that stays one", async () => {
  const { default: MatchPhases } = await compile("components/MatchPhases.jsx", {
    "../services/match-xg.js": none, "../services/format.js": format, "../hooks/useAccess.js": none, "../hooks/useMatchSection.js": none,
    "../services/match-clock.js": clock, "../services/match-phases.js": none, "./MatchStudio.jsx": none, "./HomeCommon.jsx": HomeCommon,
    "./Hint.jsx": none, "./MatchSummaryShots.jsx": none, "./UI.jsx": none, "./SelectPill.jsx": () => null,
  });
  const rows = [{}, {}, {}, { minute: 16, period: "FirstHalf" }, { minute: 17, period: "FirstHalf" }, { minute: 90, minuteAdded: 4, period: "SecondHalf" }];
  const finishes = [...CLOCKS, CLOCKS[0], CLOCKS[0], [2, 5640]].map(step)
    .map((end, i) => ({ id: end.id, end, steps: [end], row: { side: "home", goal: true, player: end.name, outcome: "Goal", shotXg: 0.3, ...rows[i] } }));
  const html = renderToStaticMarkup(React.createElement(MatchPhases, {
    topic: "sequences", review: {}, teams: [], match: { home: team("t_h", 3), away: team("t_a", 0) }, data: { finishes },
  }));
  const chips = [...html.matchAll(/data-finish="[^"]*"[^>]*aria-label="([^"]*)"[^>]*>.*?<span>([^<]*)<\/span>/g)].map((m) => [m[1].split(" · ")[0], m[2]]);
  assert.deepEqual(chips, [["16:27", "17′"], ["45:30", "45+1′"], ["45:20", "46′"],
    // The API's own minute of the shot first, that the list beside it writes: 16 until the match has its clock, 17 after.
    ["16:27", "16′"], ["16:27", "17′"], ["90+4:00", "90+4′"]]);
});

test("GL4: the threat's goals are told to a screen reader at the minute being played", async () => {
  assert.deepEqual(CLOCKS.map(([period, at]) => lens.minuteIn({ period, at })), ["17", "45+1", "46"]);
  assert.deepEqual([[3, 6300], [4, 7199], [2, 5640]].map(([period, at]) => lens.minuteIn({ period, at })), ["105+1", "120", "90+5"]);
  assert.deepEqual(CLOCKS.map(([period, at]) => lens.clock({ period, at })), ["16:27", "45:30", "45:20"]);
  // As the list of the shots writes it, before and after its match has its clock.
  assert.deepEqual([["shot", 16], ["shot", 17], ["ownGoal", 16]].map(([kind, minute]) => lens.minuteIn({ period: 1, at: 987, [kind]: { minute, period: "FirstHalf" } })), ["16", "17", "16"]);
  const actions = CLOCKS.map(step);
  const pack = { actions, markers: [], surface: null, finishes: actions.map((end) => ({ id: end.id, end, steps: [end], row: { goal: true, side: "home" } })) };
  const whole = lens.eventLens(pack), range = { mode: "all", lo: 0, hi: 90 };
  const { default: MatchThreat } = await compile("components/MatchThreat.jsx", {
    "../services/analysis-models.js": none, "../services/match-lens.js": lens, "../services/threat-map.js": threat, "../services/match-xg.js": { teamXg: () => [1, 1] },
    "./HomeCommon.jsx": HomeCommon, "./UI.jsx": none,
    "./analysis-kit.jsx": { Analysis: inside, Block: inside, Chart: inside, Face: () => null, Findings: () => null, Legend: () => null, Ratio: () => null, fmt: String, percent: String },
  });
  const html = renderToStaticMarkup(React.createElement(MatchThreat, {
    match: { home: team("t_h", 3), away: team("t_a", 0) }, lens: whole, view: lens.windowOf(whole, range), range, onRange: () => {}, setPieces: false, networks: [], images: new Map(), completeXg: true,
  }));
  assert.match(html, /<p class="sr-only">P0, t_h, 17′\. P1, t_h, 45\+1′\. P2, t_h, 46′<\/p>/);
});

test("GL5: the player's shots are labelled as on the match page, and added time stays in its half's last quarter", () => {
  const shot = (id, minute, period, extra) => ({ id, minute, period, teamId: "t", playerId: "p", x: 95, y: 34, xg: 0.2, isGoal: false, ...extra });
  const [game] = scoutingGames([{
    id: "m", date: "2026-09-01", home: team("t", 0), away: team("o", 0),
    shots: [
      shot("a", 1, "first_half"), shot("b", 15, "first_half"), shot("c", 16, "first_half"), shot("d", 46, "first_half"), shot("e", 45, "first_half", { minuteAdded: 2 }),
      shot("f", 46, "second_half"), shot("g", 60, "second_half"), shot("h", 90, "second_half", { minuteAdded: 4 }), shot("i", 94, "second_half"),
      // Until its match has its clock, a second half's first minute comes as 45.
      shot("j", 45, "second_half"), shot("k", 107, "second_half_extra"),
    ],
  }], [{ matchId: "m", minutes: 90, teamId: "t" }], "p");
  const told = Object.fromEntries(game.shots.map((s) => [s.id, [String(s.minute), s.quarter]]));
  assert.deepEqual(told, {
    a: ["1", 0], b: ["15", 0], c: ["16", 1], d: ["45+1", 2], e: ["45+2", 2], f: ["46", 3], g: ["60", 3], h: ["90+4", 5], i: ["90+4", 5], j: ["45", 3], k: ["107", 5],
  });
});
