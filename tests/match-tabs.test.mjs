// The match page's header, line-ups, players and analyses read from the match's families.
import test from "node:test";
import assert from "node:assert/strict";
import { matchTimeline, settledEvents } from "../dashboard/frontend/src/services/match-gaps.js";
import {
  boardRows, cardCount, cardsOf, lineupView, markerSpot, playerRows, shootersOf, sortRows, styleGroups, teamStatsByPeriod,
} from "../dashboard/frontend/src/services/match-tabs.js";

const match = { home: { id: "t_h" }, away: { id: "t_a" } };
const stat = (key, value, total) => ({ key, stat: { type: "integer", value, ...(total != null ? { total } : {}) } });
const player = (id, team, stats) => ({ player: { id, name: id.toUpperCase(), image_url: `https://img/${id}.webp` }, team_id: team,
  stats: [{ key: "top_stats", stats: Object.fromEntries(stats.map((s, i) => [`k${i}`, s])) }] });
const players = [
  player("p_a", "t_h", [stat("minutes_played", 90), stat("goals", 1), stat("expected_goals", 0.7), stat("expected_assists", 0.1), stat("accurate_passes", 30, 40), stat("duel_won", 9), stat("matchstats.headers.tackles", 2), stat("interceptions", 1)]),
  player("p_b", "t_a", [stat("minutes_played", 60), stat("goals", 0), stat("expected_goals", 0.1), stat("accurate_passes", 80, 85), stat("duel_won", 3)]),
  player("p_c", "t_a", [stat("minutes_played", 30), stat("assists", 1), stat("expected_assists", 0.9)]),
  player("p_d", "t_a", [stat("minutes_played", 0)]),
  player("p_k", "t_h", [stat("minutes_played", 90), stat("saves", 4)]),
];
const events = [
  { minute: 10, event_type: "goal", team_id: "t_h", player: { id: "p_a", name: "A" } },
  { minute: 43, event_type: "yellowcard", team_id: "t_h", player: { id: "p_a", name: "A" } },
  { minute: 60, event_type: "substitution", team_id: "t_a", player: { id: "p_b", name: "B" }, sub_in_player: { id: "p_c", name: "C" } },
  { minute: 80, event_type: "secondyellow", team_id: "t_a", player: { id: "p_c", name: "C" } },
];

test("team statistics by period, and the cards with their minute, player and side", () => {
  const periods = teamStatsByPeriod({ periods: [
    { period: "All", groups: [{ items: [{ key: "fouls", home: "14", away: "12" }, { key: "accurate_passes", home: "317 (81%)", away: "615 (91%)" }] }] },
    { period: "FirstHalf", groups: [{ items: [{ key: "BallPossesion", home: "42", away: "58" }] }] },
  ] });
  assert.deepEqual(periods.All.fouls, { home: 14, away: 12 });
  assert.deepEqual(periods.All.accurate_passes, { home: 317, away: 615 });
  assert.deepEqual(periods.FirstHalf.BallPossesion, { home: 42, away: 58 });
  const cards = cardsOf(events, match);
  assert.deepEqual(cards.map((c) => [c.minute, c.kind, c.side, c.player.name]), [[43, "yellow", "home", "A"], [80, "second", "away", "C"]]);
  assert.deepEqual(cardCount(cards), { home: { yellow: 1, red: 0 }, away: { yellow: 0, red: 1 } });
});

test("the shooters of a side, the most dangerous first, own goals left out", () => {
  const shots = [
    { teamId: "t_h", playerId: "p_a", playerName: "A", xg: 0.4, isGoal: true },
    { teamId: "t_h", playerId: "p_a", playerName: "A", xg: 0.3 },
    { teamId: "t_h", playerId: "p_e", playerName: "E", xg: 0.5 },
    { teamId: "t_h", playerId: "p_f", playerName: "F", xg: 0.9, isOwnGoal: true },
    { teamId: "t_a", playerId: "p_b", playerName: "B", xg: 2 },
  ];
  assert.deepEqual(shootersOf(shots, "t_h").map((r) => [r.name, r.shots, Math.round(r.xg * 10) / 10, r.goals]), [["A", 2, 0.7, 1], ["E", 1, 0.5, 0]]);
});

test("the line-up shows the counted stoppage-time goal from the timeline for the same scorer", () => {
  const result = { home: { id: "t_h", score: 0 }, away: { id: "t_a", score: 1 } };
  const rows = [{ id: "p_a", goals: null, ownGoals: null }];
  const cancelled = { ...events[0], id: 1, minute: 90, period: "SecondHalf", minute_added: 1 };
  const counted = { ...cancelled, id: 2, minute_added: 5, is_own_goal: true };
  const lineup = { home: { starters: [{ player_id: "p_a" }] } };
  for (const list of [[cancelled, counted], [counted, cancelled], [{ ...cancelled, minute_added: 5 }, counted]]) {
    const goals = matchTimeline(list, result, rows).rows;
    assert.deepEqual(goals.map((g) => [g.minuteAdded, g.ownGoal, g.score]), [[5, true, "0–1"]]);
    const settled = settledEvents(list, result, rows);
    assert.deepEqual(settled, [counted]);
    const starter = lineupView(lineup, settled, rows).home.starters[0];
    assert.deepEqual([starter.goals, starter.ownGoals], [[], ["90+5"]]);
  }
});

test("a goal without a known team cannot claim a settled event", () => {
  const result = { home: { id: "t_h", score: 0 }, away: { id: "t_a", score: 1 } };
  const unassigned = { ...events[0], team_id: null, is_own_goal: false };
  const counted = { ...events[0], is_own_goal: true };
  const shootout = { ...events[0], period: "Penalties" };
  const all = [unassigned, counted, events[1], shootout];
  assert.deepEqual(settledEvents(all, result, []), all);
});

test("each starter's match on the line-up, and the substitutes in the order they came on", () => {
  const rows = playerRows(players);
  assert.deepEqual([rows[0].passes, rows[0].passesTotal, rows[4].keeper], [30, 40, true]);
  const grades = new Map([["p_a", { grade: 71, imageUrl: null }]]);
  const view = lineupView({
    home: { formation: "4-4-2", starters: [{ player_id: "p_a", name: "A", pitch_x: 0.8, pitch_y: 0.2, shirt_number: "9", is_captain: true }], subs: [], coach: { name: "Coach" } },
    away: { starters: [{ player_id: "p_b", name: "B", pitch_x: 0.5, pitch_y: 0.5 }], subs: [{ player_id: "p_c", name: "C" }, { player_id: "p_d", name: "D" }] },
    home_team: { name: "Home" },
  }, events, rows, grades);
  const a = view.home.starters[0];
  assert.deepEqual([a.grade, a.goals, a.cards.map((c) => c.kind), a.captain, a.imageUrl], [71, [10], ["yellow"], true, "https://img/p_a.webp"]);
  assert.deepEqual(view.away.starters[0].off, { minute: 60, by: { id: "p_c", name: "C" } });
  assert.deepEqual(view.away.entered.map((p) => [p.name, p.on.minute, p.on.for.name]), [["C", 60, "B"]]);
  assert.deepEqual(view.away.bench.map((p) => p.name), ["D"]);
  assert.equal(view.home.coach, "Coach");
});

test("the players board: who came on, sorted by any column", () => {
  const rows = boardRows(players, events, new Map([["p_a", { grade: 71 }], ["p_b", { grade: 55 }]]));
  assert.deepEqual(rows.map((r) => r.id), ["p_a", "p_b", "p_c", "p_k"]);
  assert.deepEqual([rows[1].off, rows[2].on, rows[0].recovered, rows[1].recovered], [60, 60, 3, null]);
  assert.deepEqual(sortRows(rows, { key: "grade", direction: "desc" }).map((r) => r.id), ["p_a", "p_b", "p_c", "p_k"]);
  // A missing value goes last whatever the direction.
  assert.deepEqual(sortRows(rows, { key: "passes", direction: "asc" }).map((r) => r.id).slice(0, 2), ["p_a", "p_b"]);
  assert.equal(sortRows(rows, { key: "passes", direction: "asc" }).at(-1).passes, null);
});

test("the two teams' play by phase, a row only where both have a value", () => {
  const team = (id, possession, ppda, sca) => ({ team: { id }, territory: { possession_pct: possession }, defending: { ppda }, creation: { sca } });
  const groups = styleGroups([team("t_a", 63, 8.1, 36), team("t_h", 37, 16.7, null)], match);
  assert.deepEqual(groups.map((g) => g.title), ["Construction", "Pressing et territoire"]);
  assert.deepEqual(groups[0].rows[0], { label: "Possession", home: 37, away: 63, unit: " %" });
  assert.equal(groups[1].rows[0].lower, true);
  assert.equal(styleGroups([], match), null);
});

test("the player table and line-ups display precise grades while preserving the table's sort", () => {
  const below = 48.4903434662912;
  const above = 48.5004176439616;
  const payload = [
    player("p_a", "t_h", [stat("minutes_played", 90), stat("vega_grade", below)]),
    player("p_b", "t_h", [stat("minutes_played", 90), stat("vega_grade", above)]),
    player("p_c", "t_h", [stat("minutes_played", 90), stat("vega_grade", below)]),
    player("p_d", "t_h", [stat("minutes_played", 90), stat("vega_grade", 47.9)]),
    player("p_e", "t_h", [stat("minutes_played", 90)]),
    player("p_f", "t_h", [stat("minutes_played", 90)]),
  ];
  const ranking = new Map([
    ["p_a", { grade: 48.5, gradeExact: below }],
    ["p_b", { grade: 48.5, gradeExact: above }],
    ["p_c", { grade: 48.5 }],
    ["p_d", { grade: 48.5, gradeExact: 99 }],
    ["p_e", { grade: 0, gradeExact: 0 }],
  ]);
  const board = sortRows(boardRows(payload, [], ranking), { key: "grade", direction: "desc" });
  assert.deepEqual(board.map((row) => [row.id, row.grade, row.displayGrade]), [
    ["p_a", 48.5, below], ["p_b", 48.5, above], ["p_c", 48.5, below],
    ["p_d", 48.5, 48.5], ["p_e", 0, 0], ["p_f", null, null],
  ]);

  const lineups = { home: { starters: payload.map(({ player }) => ({ player_id: player.id, name: player.name })) } };
  const display = lineupView(lineups, [], playerRows(payload), ranking);
  assert.deepEqual(display.home.starters.map((row) => row.grade), [below, above, below, 48.5, 0, null]);
});

// iPhone, 28 December 2026: the photo of a player hid the yellow card and the exit minute of the one drawn above him.
test("a marker higher on the pitch is drawn in front of the one below it, on both sides and both pitches", () => {
  for (const standing of [true, false])
    for (const side of ["home", "away"]) {
      const spots = [[0.1, 0.2], [0.5, 0.5], [0.9, 0.8]].map(([x, y]) => markerSpot({ x, y }, side, standing)).sort((a, b) => a.top - b.top);
      assert.ok(spots[0].layer > spots[1].layer && spots[1].layer > spots[2].layer, `${side} ${standing}`);
      assert.ok(spots.every(({ layer }) => Number.isInteger(layer) && layer >= 1 && layer <= 101));
    }
  assert.deepEqual(markerSpot({ x: 0, y: 0 }, "home", true), { left: 8, top: 97, layer: 4 });
  assert.deepEqual(markerSpot({ x: 0, y: 0 }, "away", true), { left: 92, top: 3, layer: 98 });
});

test("the player sheet and the event feed share a single second-yellow dismissal", () => {
  const dismissal = { minute: 72, team_id: "t_h", player: { id: "p_a", name: "A" } };
  const events = ["secondyellow", "redcard"].map((event_type) => ({ ...dismissal, event_type }));
  const payload = { home: { starters: [{ player_id: "p_a", name: "A" }] } };
  const row = lineupView(payload, events).home.starters[0];
  assert.deepEqual(row.cards.map((c) => c.kind), ["second"]);
  assert.deepEqual(row.cards.map((c) => c.kind), cardsOf(events, match).map((c) => c.kind));
});

test("the board, timeline, player sheet and fantasy agree even when a red card comes first", async () => {
  const { matchTimeline } = await import("../dashboard/frontend/src/services/match-gaps.js");
  const { boardMoments } = await import("../dashboard/frontend/src/services/match-board.js");
  const { playedMatch } = await import("../dashboard/frontend/src/services/fantasy-analytics.js");
  const card = (event_type, id, minute) => ({ event_type, team_id: "t_h", minute, period: "second_half", player: { id } });
  const cards = [card("redcard", "a", 72), card("redcard", "b", 72), card("secondyellow", "a", 72), card("redcard", "a", 81)];
  const payload = { home: { starters: ["a", "b"].map((player_id) => ({ player_id })) } };
  const sets = [
    cardsOf(cards, match).map(({player}) => player.id),
    matchTimeline(cards, match).rows.map(({playerId}) => playerId),
    boardMoments(match, null, cards).map(({playerId}) => playerId),
    playedMatch({events: cards}).events.map(({player}) => player),
    lineupView(payload, cards).home.starters.flatMap((p, i) => p.cards.map(() => ["a","b"][i])),
  ];
  for (const ids of sets) assert.deepEqual(ids.sort(), ["a", "a", "b"]);
  assert.deepEqual(cards.map((e) => e.minute), [72, 72, 72, 81]);
});

test("a dismissal consumes only its own companion, even if a separate red was listed first", async () => {
  const { summarizeDiscipline } = await import("../dashboard/shared/player-discipline.js");
  const { playedMatch } = await import("../dashboard/frontend/src/services/fantasy-analytics.js");
  const incident = { team_id: "t_h", player: { id: "p_a" }, period: 2 };
  const red = { ...incident, event_type: "redcard", minute: 70 };
  const second = { ...red, event_type: "secondyellow" };
  const list = [{...red, minute: 65}, red, second];
  assert.deepEqual(cardsOf(list, match).map(({minute}) => minute), [65, 70]);
  const tally = summarizeDiscipline("p_a", [{events: [red, second, {...red}]}]);
  assert.equal(tally.directRed, 1);
  assert.equal(tally.secondYellow, 1);
  const cancelled = {...second, cancelled: true};
  assert.deepEqual(playedMatch({events: [cancelled, red]}).events.filter((e) => !e.cancelled).map(e => e.player), ["p_a"]);
});

test("one dismissal retains the player named only on the companion card", async () => {
  const { summarizeDiscipline, withoutCompanionReds } = await import("../dashboard/shared/player-discipline.js");
  const { matchTimeline } = await import("../dashboard/frontend/src/services/match-gaps.js");
  const { playedMatch } = await import("../dashboard/frontend/src/services/fantasy-analytics.js");
  const at = { team_id: "t_h", minute: 70, period: "second_half" };
  const second = Object.freeze({ ...at, event_type: "secondyellow" });
  const red = Object.freeze({ ...at, event_type: "redcard", player: { id: "p_a", name: "A" } });
  for (const events of [[second, red], [red, second]]) {
    assert.deepEqual(cardsOf(events, match).map(({ kind, player }) => [kind, player.id]), [["second", "p_a"]]);
    assert.deepEqual(matchTimeline(events, match).rows.map(({ playerId }) => playerId), ["p_a"]);
    assert.deepEqual(playedMatch({events}).events.map(({ player }) => player), ["p_a"]);
    const record = summarizeDiscipline("p_a", [{events}]);
    assert.deepEqual([record.secondYellow, record.directRed], [1, 0]);
  }
  for (const other of [{ cancelled: true }, { minute_added: 1 }, { team_id: "t_a" }, { player: { id: "p_b" } }])
    assert.equal(withoutCompanionReds([{ ...second, ...other }, red]).length, 2);
  const twoReds = [red, { ...red, player: { id: "p_b" } }, second];
  assert.deepEqual(withoutCompanionReds(twoReds), twoReds, "an ambiguous companion has no known owner");
});
