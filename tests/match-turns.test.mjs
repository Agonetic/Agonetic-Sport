// « Tournants » (docs/FAILURE_MODES_MATCH_TURNS.md, MT-1 to MT-13), written before the code.
import test from "node:test";
import assert from "node:assert/strict";
import { timeline } from "../dashboard/shared/inplay.js";
import { reviewShots } from "../dashboard/frontend/src/services/match-summary.js";
import {
  closest,
  curve,
  likelier,
  matchTurns,
  play,
  stateAt,
  weights,
  worth,
} from "../dashboard/frontend/src/services/match-turns.js";

const near = (a, b, by = 1e-9, what = "") =>
  assert.ok(Math.abs(a - b) <= by, `${what} ${a} is not within ${by} of ${b}`);
const INPLAY = {
  profile: [0.135, 0.141, 0.156, 0.183, 0.16, 0.165, 0.06],
  down: 0.55,
  up: 1.6,
  ahead: 1,
  behind: 1,
};
const RATES = { home: 1.48, away: 1.32 };
let next = 0;
/** A shot of the site's own shape; `side` is the shooter's. */
const shot = (side, minute, xg, more = {}) => ({
  id: "s" + ++next,
  teamId: side,
  playerId: `${side}-9`,
  playerName: `${side} nine`,
  period: minute > 45 ? "SecondHalf" : "FirstHalf",
  minute,
  xg,
  vegaXg: xg,
  isGoal: false,
  isOnTarget: false,
  type: "Miss",
  ...more,
});
const goal = (side, minute, xg, more = {}) =>
  shot(side, minute, xg, {
    isGoal: true,
    isOnTarget: true,
    type: "Goal",
    agoneticXgot: 0.6,
    ...more,
  });
function match(shots, { reds = [], events, ...answer } = {}) {
  const score = { home: 0, away: 0 };
  const goals = [];
  for (const s of shots)
    if (s.isGoal) {
      const side = s.isOwnGoal
        ? { home: "away", away: "home" }[s.teamId]
        : s.teamId;
      score[side]++;
      const end = s.period === "FirstHalf" ? 45 : 90;
      goals.push({
        kind: "goal",
        side,
        minute: Math.min(s.minute, end),
        added: Math.max(0, s.minute - end),
      });
    }
  const review = reviewShots({
    home: { id: "home", score: score.home },
    away: { id: "away", score: score.away },
    shots,
  });
  const all = events ?? [...goals, ...reds].sort((a, b) => a.minute - b.minute);
  const past = {
    rates: RATES,
    inplay: INPLAY,
    rho: -0.03,
    model: { version: "inplay-v3" },
    events: all,
    ...answer,
  };
  return { review, past };
}
const read = (shots, options, seconds) => {
  const { review, past } = match(shots, options);
  return matchTurns(review, past, seconds);
};
const RED = (side, minute) => ({ kind: "red", side, minute, added: 0 });
/** 2–4, a dismissal, stoppage time in both halves and an own goal. */
const busy = () => [
  goal("away", 1, 0.11, { agoneticXgot: 0.15 }),
  shot("home", 8, 0.05, { isOnTarget: true, type: "AttemptSaved", xgot: 0.2 }),
  goal("home", 12, 0.16),
  goal("away", 47, 0.3, { period: "FirstHalf" }),
  shot("home", 46, 0.2),
  goal("home", 61, 0, { isOwnGoal: true, type: "OwnGoal", vegaXg: null }),
  goal("away", 75, 0.4),
  shot("home", 80, 0.35),
  goal("home", 93, 0.1),
];
const total = (r) =>
  r.start +
  r.clock +
  Object.values(r.causes).reduce((t, [h, a]) => t + h + a, 0);

test("matching totals cannot stand in for the model minute and credited side of each goal", () => {
  const home = goal("home", 46, 0.2, {period:"FirstHalf"});
  const away = goal("away", 46, 0.2);
  const events = (a,b) => [{kind:"goal",side:"away",minute:b}, {kind:"goal",side:"home",minute:a}];
  assert.equal(read([home,away],{ events:events(46,45) }) === null,true);
  assert.ok(read([home,away],{ events:events(45,46) }));
  assert.ok(read([goal("home",46,0.2),away],{ events:events(46,46) }));
});

test("a late dismissal after the last shot is reached by the chart", () => {
  const game = read([shot("home",40,0.1)],{ reds:[{...RED("away",90),added:6}] });
  const line = curve(game,play(game,0),0);
  assert.equal(line.filter(([minute])=>minute===96).length,2);
  assert.ok(game.length>96);
});

test("zero on target is retained when a save is turned into a goal", () => {
  const saved = shot("home",12,0.4,{type:"AttemptSaved",isOnTarget:true,xgot:0});
  const flipped = play(read([saved]),0,{flips:new Set([saved.id])}).rows[0];
  assert.equal(flipped.xgot,0);
});

test("the shot panel distinguishes an on-target zero from a miss", async (t) => {
  const { tree } = await import("./support/render-tree.mjs");
  const { openPage } = await import("./support/drive-component.mjs");
  const { renderToStaticMarkup } = await import("./support/render-component.mjs");
  const Turns = tree({
    "i18n/I18nProvider.jsx": {useI18n:()=>({t:String, td:String})},
    "components/HomeCommon.jsx": {clubLabel:String},
    "components/Hint.jsx": {},
    "components/UI.jsx": {},
    "components/analysis-kit.jsx": {Crest:()=>null, Face:()=>null, fmt:String, percent:String,signed:String,toneOf:()=>""},
  })("components/MatchTurns.jsx").default;
  const item = goal("home",12,0.4,{agoneticXgot:0});
  const board = await openPage(t).mount(Turns,{match:{home:{name:"A"},away:{name:"B"}},game:read([item]),players:[],images:new Map()});
  const panel = renderToStaticMarkup(board.find(({type})=>type?.name==="ShotPanel"));
  assert.ok(panel.includes("xGOT 0") && panel.includes("analysis.turns.conceded"));
  assert.ok(!panel.includes("club.shots.outcome.off"));
});

test("MT-1: the probabilities are the page's own before the 90th", () => {
  const { review, past } = match(busy(), { reds: [RED("home", 55)] });
  const expected = timeline(
    RATES.home,
    RATES.away,
    past.events,
    { ...INPLAY, version: "inplay-v3" },
    -0.03,
    90,
  );
  assert.equal(expected.length, 91);
  const game = matchTurns(review, past);
  const real = play(game, 0);
  for (const p of expected.slice(0, 90)) {
    const [home, draw, away] = game.odds(p.minute, stateAt(real, p.minute));
    near(home, p.home, 1e-9, `${p.minute}′`);
    near(draw, p.draw, 1e-9);
    near(away, p.away, 1e-9);
  }
});

test("MT-2: from the kick-off to the result, the parts add up", () => {
  const game = read(busy(), { reds: [RED("away", 30)] });
  const flips = new Set([game.shots[0].id, game.shots.at(-2).id]);
  for (const side of [0, 1])
    for (const change of [
      {},
      { flips },
      { flips, red: { k: 1, minute: 20 } },
    ]) {
      const r = play(game, side, change);
      near(total(r), r.end);
      assert.ok([0, 1].includes(r.end));
      for (const e of r.rows)
        if (e.kind === "shot" && !e.own)
          near(e.chance + e.strike + e.keeper, e.goal ? e.stake : 0);
    }
  assert.deepEqual(play(game, 0).score, [2, 4]);
  assert.equal(play(game, 0).end, 0);
  assert.equal(play(game, 1).end, 1);
});

test("MT-3: an own goal helps the opponent and nobody's record", () => {
  const game = read(busy());
  const own = play(game, 1).rows.find((e) => e.own);
  assert.equal(own.k, 1);
  assert.ok(own.stake > 0);
  near(play(game, 1).causes.own[1], own.stake);
  const { shooters } = weights(play(game, 1), 1);
  assert.equal(
    shooters.reduce((n, p) => n + p.shots, 0),
    game.shots.length - 1,
  );
  const turned = play(game, 0, { flips: new Set([own.id]) });
  assert.deepEqual(turned.score, [2, 4]);
});

test("MT-4: stoppage time keeps its half and its place", () => {
  const { shots } = read(busy());
  const at = (minute) => shots.findIndex((s) => s.row.minute === minute);
  assert.ok(at(47) < at(46));
  assert.equal(shots[at(47)].minute, 45);
  assert.equal(shots[at(93)].minute, 93);
  const split = read([
    goal("home", 45, 0.2, { minuteAdded: 3, period: "FirstHalf" }),
    goal("away", 90, 0.2, { minuteAdded: 4 }),
  ]);
  assert.deepEqual(
    split.shots.map((s) => s.minute),
    [45, 94],
  );
});

test("MT-5: seconds order one minute, and a dismissal comes first", () => {
  const first = goal("home", 60, 0.7),
    second = shot("away", 60, 0.1);
  const seconds = new Map([
    [first.id, 3650],
    [second.id, 3610],
  ]);
  assert.deepEqual(
    read([first, second], {}, seconds).shots.map((s) => s.id),
    [second.id, first.id],
  );
  assert.deepEqual(
    read([first, second]).shots.map((s) => s.id),
    [first.id, second.id],
  );
  const rows = play(read([first, second], { reds: [RED("away", 60)] }), 0).rows;
  assert.deepEqual(
    rows.map((e) => e.kind),
    ["red", "shot", "shot"],
  );
});

test("MT-6: missing shot detail cannot decide whether a chance was missed or saved", () => {
  const game = read([
    shot("home", 10, 0.3, { isOnTarget: null, type: null }),
    shot("home", 15, 0.1, { isOnTarget: null, type: null, xgot: 0.2 }),
  ]);
  const played = play(game, 0);
  const [unresolved, saved] = played.rows;
  assert.equal(unresolved.xgot, null);
  assert.equal(unresolved.keeper, undefined);
  assert.equal(unresolved.strike, undefined);
  near(unresolved.chance + unresolved.finish, 0);
  near(played.causes.finish[0], unresolved.finish);
  near(saved.xgot, 0.2);
  near(total(played), played.end);
  const { faced } = weights(played, 0);
  assert.equal(faced[1].shots, 1);
  near(faced[1].xgot, 0.2);
  const scored = play(game, 1, { flips: new Set([unresolved.id]) });
  near(total(scored), scored.end);
  assert.equal(weights(scored, 1).faced[1].goals, 1);
});

test("MT-6: a framed shot without xGOT is judged on its xG", () => {
  const game = read([
    goal("home", 20, 0.3, { agoneticXgot: null }),
    goal("home", 30, 0.3, { agoneticXgot: null, xgot: 0.5 }),
    shot("away", 40, 0.2),
  ]);
  const [bare, provider, wide] = play(game, 0).rows;
  const keeper = weights(play(game, 0), 0).faced[1];
  assert.equal(keeper.shots, 2);
  assert.equal(keeper.xgot, null);
  near(keeper.value, -bare.keeper - provider.keeper);
  assert.equal(bare.xgot, null);
  near(bare.strike, 0);
  near(bare.keeper, bare.stake * 0.7);
  assert.equal(provider.xgot, 0.5);
  assert.equal(wide.xgot, 0);
  near(wide.keeper, 0);
  const turned = play(game, 0, { flips: new Set([wide.id]) }).rows[2];
  assert.equal(turned.xgot, null, "a wide shot that goes in was not wide");
  near(turned.strike, 0);
  near(turned.keeper, turned.stake * 0.8);
});

test("a genuine zero xGOT on target stays in the keeper's faced total", () => {
  const game = read([shot("home", 30, 0.15, { type: "AttemptSaved", isOnTarget: true, xgot: 0 })]);
  const keeper = weights(play(game, 0), 0).faced[1];
  assert.equal(keeper.shots, 1);
  assert.equal(keeper.xgot, 0);
});

test("MT-7: a match the model cannot explain is not offered", () => {
  const good = () => [goal("home", 20, 0.3), shot("away", 40, 0.2)];
  assert.ok(read(good()));
  assert.equal(matchTurns(null, null), null);
  assert.equal(matchTurns(match(good()).review, null), null);
  assert.equal(read([]), null);
  assert.equal(read([goal("home", 20, 0.3, { xg: null, vegaXg: null })]), null);
  assert.equal(read(good(), { events: [] }), null);
  assert.equal(read(good(), { model: { version: "inplay-v2" } }), null);
  assert.equal(read(good(), { extraTime: true }), null);
  assert.equal(read(good(), { rates: null }), null);
  assert.equal(
    read([goal("home", 100, 0.3, { period: "ExtraFirstHalf" })]),
    null,
  );
  const { review, past } = match(good());
  review.rows[0].score = null;
  assert.equal(matchTurns(review, past), null);
});

test("MT-8 and MT-9: the closest other result, and how likely it was", () => {
  const game = read([
    goal("home", 10, 0.1),
    goal("home", 20, 0.5),
    goal("away", 30, 0.2),
    shot("away", 40, 0.4),
    shot("home", 50, 0.9),
  ]);
  assert.equal(closest(game, 1), null, "the real result");
  const draw = closest(game, 0);
  assert.deepEqual(draw.score, [1, 1]);
  assert.deepEqual(
    draw.shots.map((s) => s.minute),
    [10],
  );
  near(draw.ratio, 9);
  const lost = closest(game, -1);
  assert.deepEqual(lost.score, [0, 1]);
  assert.deepEqual(
    lost.shots.map((s) => s.minute),
    [10, 20],
  );
  near(lost.ratio, 9);
  near(likelier([game.shots[3]]), 0.4 / 0.6);
  assert.equal(
    closest(read([goal("home", 10, 0.2), goal("home", 20, 0.2)]), -1),
    null,
    "three shots needed, two known",
  );
  const sure = closest(read([goal("home", 10, 1), shot("home", 20, 0)]), 0);
  assert.ok(Number.isFinite(sure.ratio) && sure.ratio > 0);
});

test("MT-10: a scenario leaves the real match alone", () => {
  const game = read(busy());
  const before = JSON.stringify(play(game, 0));
  const id = game.shots[0].id;
  const changed = play(game, 0, { flips: new Set([id]) });
  assert.deepEqual(changed.score, [2, 3]);
  assert.equal(changed.rows[0].goal, false);
  assert.equal(JSON.stringify(play(game, 0)), before);
  assert.equal(JSON.stringify(play(game, 0, { flips: new Set() })), before);
  assert.equal(game.shots[0].goal, true);
});

test("MT-10: an added dismissal lowers its side's chance", () => {
  const game = read(busy());
  const real = play(game, 0);
  const less = play(game, 0, { red: { k: 0, minute: 30 } });
  const more = play(game, 0, { red: { k: 1, minute: 30 } });
  const win = (r) => game.odds(40, stateAt(r, 40))[0];
  assert.ok(win(less) < win(real) && win(real) < win(more));
  assert.equal(win(play(game, 0, { red: { k: 0, minute: 41 } })), win(real));
});

test("MT-10: weights are signed for the player's own side", () => {
  const game = read(busy());
  for (const side of [0, 1]) {
    const { shooters, faced } = weights(play(game, side), side);
    const away = shooters.find((p) => p.k === 1);
    assert.ok(away.value > 0, "three goals above their xG");
    assert.equal(away.goals, 3);
    near(away.xg, 0.81);
    assert.equal(faced[0].goals, 3, "the home goalkeeper faced the away goals");
    assert.equal(faced[1].goals, 2, "not the own goal");
    assert.ok(faced[0].value < 0);
  }
});

test("MT-13: scoring never lowers one's own chance", () => {
  const rout = Array.from({ length: 7 }, (_, i) => goal("home", 5 + i, 0.3));
  const game = read([...rout, shot("home", 90, 0.3, { minuteAdded: 5 })]);
  for (const e of play(game, 0).rows) assert.ok(e.stake >= -1e-12);
  for (const e of play(game, 1).rows) assert.ok(e.stake <= 1e-12);
});

test("the curve runs from the kick-off to the result without going back", () => {
  const game = read(busy());
  const real = play(game, 1);
  const line = curve(game, real, 1);
  assert.equal(line[0][0], 0);
  near(line[0][1], real.start);
  assert.deepEqual(line.at(-1), [game.length, 1]);
  assert.ok(game.length > 93);
  line.forEach(([m, v], i) => {
    assert.ok(!i || m >= line[i - 1][0]);
    assert.ok(v >= 0 && v <= 1);
  });
  // Two values at a goal's minute: before and after it.
  assert.equal(line.filter(([m]) => m === 12).length, 2);
});

test("MT-14: the view walks the match once per state of dismissals", () => {
  let minutes = 0;
  const profile = new Proxy(INPLAY.profile, {
    get(shares, key) {
      if (/^\d+$/.test(String(key))) minutes++;
      return shares[key];
    },
  });
  const game = read(busy(), {
    reds: [RED("home", 55)],
    inplay: { ...INPLAY, profile },
  });
  for (const side of [0, 1]) {
    const played = play(game, side);
    curve(game, played, side);
    for (const k of [0, 1]) worth(game, played, side, k);
  }
  assert.ok(minutes <= 2 * 98, `${minutes} minutes walked`);
});
