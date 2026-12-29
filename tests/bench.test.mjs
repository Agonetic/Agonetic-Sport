// « Attaquer ou défendre » (docs/FAILURE_MODES_TOOLS.md, BT-1 to BT-7), written before the code.
import test from "node:test";
import assert from "node:assert/strict";
import { CTMC_MAX_DIFF, STOPPAGE_MIX, ctmcOutcome, ctmcReader } from "../dashboard/shared/inplay.js";
import { bench, nextPlan, PLANS } from "../dashboard/frontend/src/services/bench.js";

const model = { version: "inplay-v3", profile: [0.135, 0.141, 0.156, 0.183, 0.16, 0.165, 0.06], down: 0.545, up: 1.605, ahead: 1, behind: 1 };
const near = (a, b, by = 1e-9, what = "") => assert.ok(Math.abs(a - b) <= by, `${what} ${a} is not within ${by} of ${b}`);
const make = (more = {}) => bench({ rates: [1.5, 1.2], model, tempo: { close: [0.7, 0.7], open: [1.4, 1.4] }, worth: "league", ...more });

test("BT-1 the usual game all along is the live model", () => {
  for (const reds of [[0, 0], [1, 0], [0, 2]]) {
    const b = make({ reds });
    for (const minute of [0, 33, 60, 89, 90]) for (const diff of [-2, 0, 1]) {
      const live = ctmcOutcome(1.5, 1.2, minute, Math.max(diff, 0), Math.max(-diff, 0), ...reds, model);
      b.kept("usual", minute, diff).chances.forEach((p, i) => near(p, live[i], 1e-9, `${minute} ${diff}`));
    }
  }
});

test("the six transitions for a minute share its goal profile", () => {
  let reads = 0;
  const profile = model.profile.slice();
  for (const [i, share] of model.profile.entries())
    Object.defineProperty(profile, i, { get() { reads++; return share; } });
  const game = make({ model: { ...model, profile } });
  for (const plan of PLANS) game.kept(plan, 0, 0);
  assert.ok(reads > 0 && reads <= game.last + 1, `${reads} profile reads for ${game.last + 1} minutes`);
});

test("BT-1/5 each saved plan matches the live model at its own tempo, including stoppage and score limits", () => {
  const rates = [1.73, 1.14], reds = [3, 1], tempo = { close: [0.8, 0.6], open: [1.25, 2.2] };
  const game = make({ rates, reds, tempo, worth: "cup" });
  for (const plan of PLANS) {
    const [a, b] = tempo[plan] ?? [1, 1];
    const read = ctmcReader(rates[0] * a, rates[1] * b, model);
    for (let minute = 0; minute <= game.last + 1; minute++) {
      // The live reader already knows the game continued. The bench includes a possible whistle right now.
      const left = STOPPAGE_MIX.filter(([added]) => minute <= 90 + added);
      const now = left.find(([added]) => minute === 90 + added);
      const over = now ? now[1] / left.reduce((t, [, w]) => t + w, 0) : 0;
      for (let diff = -CTMC_MAX_DIFF - 1; diff <= CTMC_MAX_DIFF + 1; diff++) {
        const actual = game.kept(plan, minute, diff);
        const expected = read(minute, Math.max(diff, 0), Math.max(-diff, 0), ...reds, Math.max(0, minute - 90));
        actual.chances.forEach((p, i) => {
          const stopped = Number(i === 1 - Math.sign(diff));
          near(p, over * stopped + (1 - over) * expected[i], 1e-9, `${plan} ${minute} ${diff}`);
        });
        assert.equal(actual.value, actual.chances[0] + actual.chances[1] / 2);
      }
    }
  }
});

test("BT-2 following the plan is worth at least any single plan", () => {
  for (const worth of ["league", "cup"]) {
    const b = make({ worth });
    for (let minute = 0; minute < 96; minute += 7) for (let diff = -3; diff <= 3; diff++)
      for (const plan of PLANS) assert.ok(b.best(minute, diff).value >= b.kept(plan, minute, diff).value - 1e-12, `${worth} ${minute} ${diff} ${plan}`);
  }
  const redCards = make({ reds: [1, 1] });
  for (const minute of [0, 45, 90, 97]) for (let diff = -8; diff <= 8; diff++) {
    near(redCards.best(minute, diff).chances.reduce((x, y) => x + y, 0), 1);
    for (const plan of PLANS) near(redCards.kept(plan, minute, diff).chances.reduce((x, y) => x + y, 0), 1);
  }
});

test("BT-2 behind late in the game one opens up, ahead one closes", () => {
  const b = make();
  assert.equal(b.plan(85, -1), "open");
  assert.equal(b.plan(85, 1), "close");
  assert.equal(b.plan(84, -1), "open", "and not for the last minutes alone");
});

test("BT-3 a plan that changes nothing is never advised", () => {
  const b = make({ tempo: { close: [1, 1], open: [1, 1] } });
  for (let minute = 0; minute < 96; minute += 5) for (let diff = -3; diff <= 3; diff++) assert.equal(b.plan(minute, diff), "usual");
  assert.equal(nextPlan(b, 0, -1), null);
  // Conceding far more than one scores is not worth it when level.
  assert.notEqual(make({ tempo: { close: [0.7, 0.7], open: [1.05, 2.5] } }).plan(60, 0), "open");
});

test("BT-3 a tiny advantage keeps the usual plan, equal improvements prefer closing", () => {
  const tied = (x) => make({ tempo: { close: [x, x], open: [x, x] } });
  const small = tied(1 + 1e-8), clear = tied(1.4);
  assert.ok(small.kept("open", small.last, -1).value > small.kept("usual", small.last, -1).value);
  assert.equal(small.plan(small.last, -1), "usual");
  assert.equal(clear.plan(clear.last, -1), "close");
});

test("clamped reads reuse ordinary chance arrays without sharing a temporary row", () => {
  const game = make(), first = game.best(0, -CTMC_MAX_DIFF).chances;
  assert.ok(Array.isArray(first));
  assert.equal(game.best(-1, -999).chances, first);
  assert.notEqual(game.best(1, -CTMC_MAX_DIFF).chances, first);
  assert.notEqual(game.kept("usual", 0, -CTMC_MAX_DIFF).chances, first);
  const final = game.kept("open", game.last + 1, 0).chances;
  assert.deepEqual(final, [0, 1, 0]);
  assert.equal(game.best(999, 0).chances, final);
});

test("reading a fixed plan backwards uses its original inputs and unedited probabilities", () => {
  const profile = model.profile.slice(), tempo = { close: [0.7, 0.7], open: [1.4, 1.4] };
  const game = make({ model: { ...model, profile }, tempo }), control = make();
  const later = game.kept("open", 72, 0);
  profile.fill(0);
  tempo.open.fill(0);
  later.chances.fill(0);
  for (const minute of [71, 96, 12, 88, 0])
    assert.deepEqual(game.kept("open", minute, 0), control.kept("open", minute, 0));
});

test("BT-4 a draw is worth a third in a league, half in a tie", () => {
  const chances = make().kept("usual", 70, 0).chances;
  near(make().kept("usual", 70, 0).value, 3 * chances[0] + chances[1], 1e-12);
  near(make({ worth: "cup" }).kept("usual", 70, 0).value, chances[0] + chances[1] / 2, 1e-12);
});

test("BT-7 the change of advice is the first minute whose best plan is another, within the ninety", () => {
  const b = make({ rates: [1.08, 1.98], tempo: { close: [0.7, 0.7], open: [1.3, 1.5] } }); // An outsider: he closes first, and opens later.
  let seen = 0;
  for (let diff = -3; diff <= 3; diff++) for (let minute = 0; minute <= 90; minute += 3) {
    const next = nextPlan(b, minute, diff), now = b.plan(minute, diff);
    const end = next?.minute ?? 90;
    for (let m = minute; m < end; m++) assert.equal(b.plan(m, diff), now, `${minute} ${diff} ${m}`);
    if (!next) continue;
    seen++;
    assert.ok(next.minute < 90 && next.plan !== now);
    assert.equal(b.plan(next.minute, diff), next.plan);
  }
  assert.ok(seen > 0);
});
