/**
 * The rest of a league season played many times over, twice each time: as forecast, and as asked. Both read the same
 * draws, so what separates them comes from the question alone and not from chance. It starts from what the reads already
 * publish, the results and each coming match's expected goals, and asks the base for nothing. FAILURE_MODES.md, section 9.
 *
 * A result imposed says nothing of the matches after it: they keep their published chances, as on the site's match page
 * (services/analysis-models.js, leagueStakes).
 */
import { generator, LEVEL_SLOPE, LEVEL_SPREAD, seasonStart } from "../../../../dashboard/frontend/src/services/analysis-models.js";

export const RUNS = 10_000;
const SEED = 17;
const GOALS_MAX = 15;
/** A place in the table as one number: points, then goal difference, then goals scored, then a draw between 0 and 1. */
const POINT = 2 ** 24,
  MARGIN = 2 ** 12;

/** Goals from one draw: the same draw never gives fewer goals to a higher rate. */
function goalsOf(u, rate) {
  let k = 0,
    p = Math.exp(-rate),
    sum = p;
  while (u > sum && k < GOALS_MAX) sum += p *= rate / ++k;
  return k;
}

/** P(k goals) and P(k goals or fewer), up to GOALS_MAX. */
function lawOf(rate) {
  const at = new Float64Array(GOALS_MAX + 1),
    upTo = new Float64Array(GOALS_MAX + 1);
  for (let k = 0, p = Math.exp(-rate), sum = 0; k <= GOALS_MAX; p *= rate / ++k) {
    at[k] = p;
    upTo[k] = sum += p;
  }
  return { at, upTo };
}

/** Which of the weights `weightOf(k)` the draw falls on. */
function pick(u, weightOf) {
  let total = 0;
  for (let k = 0; k <= GOALS_MAX; k++) total += weightOf(k);
  let left = u * total,
    last = 0;
  for (let k = 0; k <= GOALS_MAX; k++) {
    const weight = weightOf(k);
    if (weight > 0) last = k;
    if ((left -= weight) <= 0 && weight > 0) return k;
  }
  return last;
}

/** A score among those that give the result asked, as likely against each other as the two sides' goals make them. */
export function scoreGiven(result, [home, away], u, v) {
  if (result === "away") return scoreGiven("home", [away, home], v, u).reverse();
  const own = lawOf(home),
    other = lawOf(away);
  if (result === "draw") {
    const k = pick(u, (i) => own.at[i] * other.at[i]);
    return [k, k];
  }
  const goals = pick(u, (i) => (i ? own.at[i] * other.upTo[i - 1] : 0));
  return [goals, pick(v, (j) => (j < goals ? other.at[j] : 0))];
}

/** Two normal draws' worth of level: how far a club may still be from what is known of it, the more so the more it has left to play. */
const normal = (random) => Math.sqrt(-2 * Math.log(1 - random())) * Math.cos(2 * Math.PI * random());

function add(table, h, a, goalsHome, goalsAway) {
  table[h] += (goalsHome > goalsAway ? 3 : goalsHome === goalsAway ? 1 : 0) * POINT + (goalsHome - goalsAway) * MARGIN + goalsHome;
  table[a] += (goalsAway > goalsHome ? 3 : goalsHome === goalsAway ? 1 : 0) * POINT + (goalsAway - goalsHome) * MARGIN + goalsAway;
}

/** Counts one final table: each club's place. */
function rank(table, places) {
  const n = table.length;
  for (let i = 0; i < n; i++) {
    let above = 0;
    for (let j = 0; j < n; j++) above += +(table[j] > table[i]);
    places[i][above]++;
  }
}

/**
 * `start`: seasonStart's. `results`: Map(a coming match's id → "home" | "draw" | "away"). `levels`: Map(club id → the Elo
 * it gains from now on). Before and after each map club id → { points, places }, `places` being the share of
 * the replays that end at each place, the first one first. Bounds are the attainable points after imposed results.
 */
export function replaySeason(start, { results = new Map(), levels = new Map(), runs = RUNS, seed = SEED } = {}) {
  const { index, points, margin, scored, played, left, coming } = start;
  const n = points.length,
    random = generator(seed);
  const today = Float64Array.from(points, (p, i) => p * POINT + margin[i] * MARGIN + scored[i]);
  const spread = left.map((rest, i) => Math.sqrt(rest / Math.max(1, rest + played[i])) * LEVEL_SPREAD * (LEVEL_SLOPE / 400));
  const gained = new Float64Array(n);
  for (const [id, elo] of levels) if (index.has(id)) gained[index.get(id)] = (elo * LEVEL_SLOPE) / 400;
  const games = coming.map((game) => ({ ...game, result: results.get(game.match.id), gain: Math.exp(gained[game.h] - gained[game.a]) }));
  const earned = points.slice(), open = left.slice();
  for (const { h, a, result } of games) {
    if (!result) continue;
    earned[h] += result === "home" ? 3 : result === "draw" ? 1 : 0;
    earned[a] += result === "away" ? 3 : result === "draw" ? 1 : 0;
    open[h]--;
    open[a]--;
  }
  const bounds = new Map([...index].map(([id, i]) => [id, [earned[i], earned[i] + 3 * open[i]]]));
  const count = () => ({ points: new Float64Array(n), places: Array.from({ length: n }, () => new Float64Array(n)) });
  const before = count(),
    after = count();
  const level = new Float64Array(n),
    asForecast = new Float64Array(n),
    asAsked = new Float64Array(n);
  for (let run = 0; run < runs; run++) {
    for (let i = 0; i < n; i++) {
      level[i] = normal(random) * spread[i];
      asForecast[i] = asAsked[i] = today[i] + random();
    }
    for (const { h, a, home, away, result, gain } of games) {
      const gap = Math.exp(level[h] - level[a]),
        u = random(),
        v = random();
      const goalsHome = goalsOf(u, home * gap),
        goalsAway = goalsOf(v, away / gap);
      add(asForecast, h, a, goalsHome, goalsAway);
      if (result) add(asAsked, h, a, ...scoreGiven(result, [home * gap * gain, away / gap / gain], u, v));
      else if (gain === 1) add(asAsked, h, a, goalsHome, goalsAway);
      else add(asAsked, h, a, goalsOf(u, home * gap * gain), goalsOf(v, away / gap / gain));
    }
    for (const [table, out] of [[asForecast, before], [asAsked, after]]) {
      rank(table, out.places);
      // The goal difference may be below zero: a rounded division, not a floored one.
      for (let i = 0; i < n; i++) out.points[i] += Math.round(table[i] / POINT);
    }
  }
  const mean = ({ points: total, places }) => new Map([...index].map(([id, i]) => [id, { points: total[i] / runs, places: Array.from(places[i], (hits) => hits / runs) }]));
  return { before: mean(before), after: mean(after), bounds };
}

export { seasonStart };
