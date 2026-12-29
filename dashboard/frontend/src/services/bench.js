// When to open a game up: the best plan at each minute and score, found backwards from the final
// whistle with the site's live model. Failure modes: docs/FAILURE_MODES_TOOLS.md § 2.
import {
  CTMC_MAX_DIFF,
  CTMC_SUBSTEPS,
  MAX_RED,
  minuteShare,
  STOPPAGE_MIX,
} from "../../../shared/inplay.js";

export const PLANS = ["close", "usual", "open"];
/** What a win, a draw and a loss are worth. A tie still level goes to extra time: half. */
export const WORTH = { league: [3, 1, 0], cup: [1, 0.5, 0] };
const LAST = 90 + Math.max(...STOPPAGE_MIX.map(([minutes]) => minutes)),
  SIZE = 2 * CTMC_MAX_DIFF + 1,
  WIDTH = 3 * SIZE;
const SAME = 1e-9;

/** The chance that the referee blows at this minute, the match having lasted until it. */
const whistle = (minute) => {
  const left = STOPPAGE_MIX.filter(([m]) => 90 + m >= minute),
    here = left.find(([m]) => 90 + m === minute);
  return here ? here[1] / left.reduce((t, [, w]) => t + w, 0) : 0;
};

const STOP = Array.from({ length: LAST }, (_, m) => whistle(m));
const scoreIndex = (diff) =>
  Math.max(-CTMC_MAX_DIFF, Math.min(CTMC_MAX_DIFF, diff)) + CTMC_MAX_DIFF;
const minuteIndex = (minute) => Math.max(0, Math.min(LAST, minute));

/**
 * { best, kept, plan }, each read at (minute, goal difference). `rates`: goals per match of the
 * side on the bench, then of the other; `tempo`: what the two other plans multiply them by;
 * `reds`: the dismissals of both.
 */
export function bench({
  rates,
  model,
  tempo,
  worth = "league",
  reds = [0, 0],
}) {
  const [win, draw, loss] = WORTH[worth],
    [mine, theirs] = reds.map((n) => Math.min(n || 0, MAX_RED)),
    own = rates[0] * model.down ** mine * model.up ** theirs,
    other = rates[1] * model.down ** theirs * model.up ** mine,
    factors = { ...tempo, usual: [1, 1] };
  const value = (c, i = 0) => win * c[i] + draw * c[i + 1] + loss * c[i + 2];
  const end = Array.from({ length: SIZE }, (_, i) =>
    i > CTMC_MAX_DIFF ? [1, 0, 0] : i === CTMC_MAX_DIFF ? [0, 1, 0] : [0, 0, 1],
  );
  const terminal = new Float64Array(end.flat()),
    shares = Array.from(
      { length: LAST },
      (_, m) => minuteShare(model.profile, m) / CTMC_SUBSTEPS,
    ),
    step = new Float64Array(WIDTH),
    tried = PLANS.map(() => new Float64Array(WIDTH));

  // Store [win, draw, loss] side by side for each score. Return the original
  // array shape on demand and preserve the same chances on repeated reads.
  function at(rows, m, diff) {
    const row = rows[m];
    if (row instanceof Float64Array) {
      const cells = [];
      for (let i = 0; i < WIDTH; i += 3)
        cells.push([row[i], row[i + 1], row[i + 2]]);
      rows[m] = cells;
    }
    const chances = rows[m][scoreIndex(diff)];
    return { chances, value: value(chances) };
  }

  // Alternate a temporary row with the destination so the last substep always lands there.
  function minuteOf(plan, minute, after, before) {
    const up = Math.min(0.45, plan.own * shares[minute]),
      down = Math.min(0.45, plan.other * shares[minute]),
      stay = 1 - up - down;
    for (let s = CTMC_SUBSTEPS; s > 0; s--) {
      const next = s % 2 ? before : step;
      for (let i = 0; i < WIDTH; i += 3) {
        const goal = Math.min(WIDTH - 3, i + 3),
          against = Math.max(0, i - 3);
        for (let k = 0; k < 3; k++)
          next[i + k] =
            up * after[goal + k] +
            down * after[against + k] +
            stay * after[i + k];
      }
      after = next;
    }
  }
  function stop(row, over) {
    if (over)
      for (let i = 0; i < WIDTH; i++)
        row[i] = over * terminal[i] + (1 - over) * row[i];
  }

  // The map needs a choice at every minute. A fixed plan's chances are only
  // displayed at the selected minute, so extend each table backwards as needed.
  const fixed = Object.fromEntries(
    PLANS.map((plan) => {
      const [a, b] = factors[plan],
        rows = [];
      rows[LAST] = end;
      return [
        plan,
        { own: own * a, other: other * b, rows, from: LAST, after: terminal },
      ];
    }),
  );
  function kept(plan, minute, diff) {
    const state = fixed[plan],
      m = minuteIndex(minute);
    while (state.from > m) {
      const i = --state.from,
        row = new Float64Array(WIDTH);
      minuteOf(state, i, state.after, row);
      stop(row, STOP[i]);
      // Keep the continuation separate from the ordinary arrays handed to readers.
      state.after = row;
      state.rows[i] = row;
    }
    return at(state.rows, m, diff);
  }

  const best = [],
    plans = [];
  best[LAST] = end;
  let after = terminal;
  for (let minute = LAST - 1; minute >= 0; minute--) {
    for (let p = 0; p < PLANS.length; p++)
      minuteOf(fixed[PLANS[p]], minute, after, tried[p]);
    const winner = new Float64Array(WIDTH),
      choices = [];
    for (let i = 0; i < WIDTH; i += 3) {
      let pick = 1;
      for (const p of [0, 2])
        if (value(tried[p], i) > value(tried[pick], i) + SAME) pick = p;
      choices.push(pick);
      for (let k = 0; k < 3; k++) winner[i + k] = tried[pick][i + k];
    }
    plans[minute] = choices;
    stop(winner, STOP[minute]);
    best[minute] = winner;
    after = winner;
  }
  return {
    last: LAST - 1,
    best: (minute, diff) => at(best, minuteIndex(minute), diff),
    kept,
    plan: (minute, diff) =>
      PLANS[plans[Math.max(0, Math.min(LAST - 1, minute))][scoreIndex(diff)]],
  };
}

/** The next minute of the ninety where the best plan at this score is another one: { minute, plan }, or null. */
export function nextPlan(game, minute, diff) {
  const now = game.plan(minute, diff);
  for (let m = minute + 1; m < 90; m++) {
    const plan = game.plan(m, diff);
    if (plan !== now) return { minute: m, plan };
  }
  return null;
}

/** The model's minute of an event: first-half stoppage time stays at 45, 90+4 is 94. */
const minuteIn = (e) =>
  e.minute >= 90 ? 90 + (e.added || e.minute - 90) : e.minute;

/** The real score of a finished match as steps { from, to, gap }, seen from `side`; `events`: the live model's. */
export function scorePath(events, side) {
  const goals = (events || [])
      .filter((e) => e.kind === "goal")
      .map((e) => ({ at: minuteIn(e), by: e.side === side ? 1 : -1 }))
      .sort((a, b) => a.at - b.at),
    steps = [{ from: 0, gap: 0 }];
  for (const { at, by } of goals) {
    const now = steps.at(-1);
    if (now.from === at) now.gap += by;
    else steps.push({ from: at, gap: now.gap + by });
  }
  const end = Math.max(95, steps.at(-1).from + 1);
  return steps.map(({ from, gap }, i) => ({
    from,
    to: steps[i + 1]?.from ?? end,
    gap,
  }));
}

/** The dismissals so far at a minute: this side's, then the other's. */
export const redsAt = (events, side, minute) => {
  const sent = (events || []).filter(
      (e) => e.kind === "red" && minuteIn(e) <= minute,
    ),
    mine = sent.filter((e) => e.side === side).length;
  return [mine, sent.length - mine];
};

/** The minutes of the ninety where, at the real score, the best plan was to open up. */
export const toAttack = (plan, steps) =>
  steps.reduce((total, { from, to, gap }) => {
    for (let m = from; m < Math.min(90, to); m++)
      total += plan(m, gap) === "open";
    return total;
  }, 0);
