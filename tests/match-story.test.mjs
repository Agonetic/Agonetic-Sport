// A finished match in one sentence, above its curve: who was winning, who was sent off, the goal that decided it.
//  MS-1 a club ahead that did not win is told at its best moment, its own goals first in the score.
//  MS-2 the goal told is the winner's, never the biggest jump of the side that lost.
//  MS-3 « fait basculer » only from under one chance in two to over it: a favourite's goal turns nothing.
//  MS-4 a draw has no winner's goal: the last one levelled it.
//  MS-5 a red card without its player, a match without a curve or without a goal say nothing rather than half of it.
//  MS-6 a share of 99.6 % is not 100 % while the match is on.
import test from "node:test";
import assert from "node:assert/strict";
import { matchStory } from "../dashboard/frontend/src/services/match-summary.js";

const point = (minute, home, draw, score) => ({ minute, home, draw, away: +(1 - home - draw).toFixed(4), score });
const goal = (id, side, minute, score, player = id) => ({ id, side, minute, score, player, period: minute > 45 ? "second_half" : "first_half", goal: true });
const red = (player, side, minute) => ({ event_type: "redcard", minute, period: "first_half", team_id: side, player: player && { id: player, name: player } });
const match = (home, away) => ({ id: "m_1", status: "finished", home: { id: "home", name: "Villa", score: home }, away: { id: "away", name: "Liverpool", score: away } });
function tell({ score, goals, steps, points, events = [] }) {
  const chart = { series: points, lines: points, goals: goals.map((g) => ({ minute: g.minute, side: g.side, label: g.score })), reds: [] };
  const changes = new Map(Object.entries(steps).map(([id, [from, to]]) => [id, { from, to }]));
  return matchStory({ match: match(...score), goals, events }, chart, changes);
}
const COMEBACK = {
  score: [2, 3],
  goals: [goal("Torres", "home", 20, "1–0"), goal("McGinn", "home", 25, "2–0"), goal("Nyoni", "away", 45, "2–1"), goal("Allister", "away", 61, "2–2"), goal("Chiesa", "away", 70, "2–3")],
  steps: { Torres: [0.35, 0.62], McGinn: [0.2, 0.84], Nyoni: [0.1, 0.27], Allister: [0.18, 0.46], Chiesa: [0.4, 0.86] },
  points: [point(0, 0.36, 0.28, [0, 0]), point(20, 0.62, 0.23, [1, 0]), point(38, 0.86, 0.1, [2, 0]), point(70, 0.02, 0.12, [2, 3]), point(90, 0, 0, [2, 3])],
};

test("MS-1, MS-2 the lead lost, then the winner's goal", () => {
  const story = tell({ ...COMEBACK, events: [red("Tyrone Mings", "home", 39)] });
  assert.deepEqual(story.led, { side: "home", score: "2–0", share: 86, minute: 38 });
  assert.equal(story.start, null);
  assert.equal(story.goal.id, "Chiesa");
  assert.deepEqual([story.side, story.from, story.to, story.kind], ["away", 40, 86, "turn"]);
  assert.deepEqual(story.reds.map((r) => [r.player, r.side, r.minute]), [["Tyrone Mings", "home", 39]]);
});

test("MS-1 a visitor's lead reads 1–0, not 0–1", () => {
  const story = tell({
    score: [2, 1],
    goals: [goal("A", "away", 10, "0–1"), goal("B", "home", 50, "1–1"), goal("C", "home", 80, "2–1")],
    steps: { A: [0.3, 0.65], B: [0.2, 0.42], C: [0.35, 0.9] },
    points: [point(0, 0.4, 0.3, [0, 0]), point(40, 0.1, 0.2, [0, 1]), point(90, 1, 0, [2, 1])],
  });
  assert.deepEqual(story.led, { side: "away", score: "1–0", share: 70, minute: 40 });
});

test("MS-3 a favourite that never trailed: where it started, its biggest goal, nothing turned", () => {
  const story = tell({
    score: [2, 0],
    goals: [goal("A", "home", 12, "1–0"), goal("B", "home", 60, "2–0")],
    steps: { A: [0.78, 0.9], B: [0.93, 0.99] },
    points: [point(0, 0.78, 0.14, [0, 0]), point(12, 0.9, 0.07, [1, 0]), point(90, 1, 0, [2, 0])],
  });
  assert.equal(story.led, null);
  assert.deepEqual(story.start, { side: "home", share: 78 });
  assert.deepEqual([story.goal.id, story.kind], ["A", "main"]);
});

test("MS-4 a draw: the side that led, then the goal that levelled it", () => {
  const story = tell({
    score: [1, 1],
    goals: [goal("A", "home", 30, "1–0"), goal("B", "away", 85, "1–1")],
    steps: { A: [0.4, 0.7], B: [0.02, 0.08] },
    points: [point(0, 0.4, 0.3, [0, 0]), point(84, 0.91, 0.08, [1, 0]), point(90, 0, 1, [1, 1])],
  });
  assert.equal(story.led.share, 91);
  assert.deepEqual([story.goal.id, story.kind, story.from], ["B", "level", undefined]);
});

test("MS-5 no curve, no goal, a goal the curve does not place, a card without a name", () => {
  assert.equal(matchStory({ match: match(1, 0), goals: COMEBACK.goals }, null, new Map()), null);
  assert.equal(tell({ ...COMEBACK, score: [0, 0], goals: [] }), null);
  assert.equal(tell({ ...COMEBACK, steps: {} }).goal, null);
  assert.deepEqual(tell({ ...COMEBACK, events: [red(null, "home", 39)] }).reds, []);
});

test("MS-6 never 100 % nor 0 % before the end", () => {
  const story = tell({ ...COMEBACK, steps: { ...COMEBACK.steps, Chiesa: [0.001, 0.999] } });
  assert.deepEqual([story.from, story.to], [1, 99]);
});
