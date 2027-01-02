import {
  halfTimeScore,
  homeShotReview,
  onPitch,
  xgTimeline,
} from "./home-insights.js";
import {
  byClock,
  clockOf,
  halfOf,
  minuteOf,
  periodKey,
  placeOf,
} from "./match-clock.js";
import { matchTimeline, scoreTimeline, wentToExtraTime } from "./match-gaps.js";
import {
  shotOnTarget,
  shotPeriod,
  shotPeriods,
  shotSituation,
  SHOT_PERIODS,
  SHOOTOUT,
} from "./match-shots.js";
import { teamXg, xgName } from "./match-xg.js";
export { matchXg, teamXg, xgName } from "./match-xg.js";

const probability = (value) =>
  Number.isFinite(value) && value >= 0 && value <= 1;

/** Which measure reads the shots: the source's when it has them all, else Agonetic's, else none. Never the two. */
function modelOf(match, attempts) {
  const own = attempts.filter((shot) => !shot.isOwnGoal);
  if (match.coverage?.shots === false || !own.length) return null;
  const whole = (key) =>
    own.every((shot) => probability(shot[key]) && Number.isFinite(shot.minute));
  return whole("xg") ? "xg" : whole("vegaXg") ? "vega" : null;
}

// Give every attempt a stable key before changing period. Scores follow the
// complete match, but the xG curve starts over for each selected period.
export function reviewShots(match, t, td) {
  const seen = new Set(),
    sources = new Map();
  const attempts = (match.shots || [])
    .flatMap((shot, i) => {
      const period = shotPeriod(shot);
      if (period === SHOOTOUT) return [];
      let id = String(shot.id ?? "");
      if (!id || seen.has(id)) id = "attempt-" + i;
      while (seen.has(id)) id += "-";
      seen.add(id);
      const item = {
        ...shot,
        id,
        period,
        situation:
          shot.isOwnGoal && shotSituation(shot.situation) === "penalty"
            ? null
            : shot.situation,
        shotType: shot.shotType ?? shot.bodyPart,
      };
      sources.set(id, item);
      return [item];
    })
    .sort(byClock);
  const { rows } = homeShotReview({ ...match, shots: attempts }, t, td);
  const xgModel = modelOf(match, attempts);
  const field = xgModel === "vega" ? "vegaXg" : "xg";
  const all = rows.map((row) => {
    const shot = sources.get(row.id);
    return {
      ...row,
      period: shot.period,
      situationKey: row.situation ? shot.situation : "Other",
      ownGoal: !!shot.isOwnGoal,
      penalty:
        row.goal &&
        !shot.isOwnGoal &&
        shotSituation(shot.situation) === "penalty",
      extra: halfOf(shot) === "other",
      onTarget: shotOnTarget(shot),
      // The figure every sum of the page is made of, the same measure for the whole match (xgModel).
      shotXg: xgModel && !shot.isOwnGoal ? shot[field] : null,
      xgModel,
      xgot: !shot.isOwnGoal && Number.isFinite(shot.xgot) ? shot.xgot : null,
      point:
        !shot.isOwnGoal && Number.isFinite(shot.x) && Number.isFinite(shot.y)
          ? onPitch(shot.x, shot.y)
          : null,
    };
  });
  const goals = all.filter((row) => row.goal);
  return {
    match,
    rows: all,
    goals,
    halfTime: halfTimeScore(all),
    xgModel: all.length === attempts.length ? xgModel : null,
    // With a shot of unknown half, the halves do not add up to the match.
    periods: attempts.every((shot) => shot.period) ? shotPeriods(attempts) : [],
    sources,
  };
}

// Fill a gap only when the two settled feeds identify the same single goal.
// Matching a surname or the minute alone could put a penalty on another scorer.
export function withGoalDetails(review, timeline, missingScore, t, td) {
  const goals = timeline.rows.filter((row) => row.kind === "goal");
  if (!goals.length || !goals.every((goal) => goal.score)) return review;
  const { match } = review;
  const evidence = new Map();
  const shots = match.shots.map((shot) => {
    if (
      !(shot.isGoal || shot.isOwnGoal) ||
      !shot.playerId ||
      shotPeriod(shot) === SHOOTOUT
    )
      return shot;
    // An untimed attempt can only match the player's sole goal on both
    // records. When the shot has a clock, stoppage time must agree too.
    const timed = Number.isFinite(shot.minute);
    const added = shot.minuteAdded ?? shot.minute_added;
    const same = (goal) =>
      goal.ownGoal === !!shot.isOwnGoal &&
      match[goal.side].id === shot.teamId &&
      goal.playerId === shot.playerId &&
      (!timed || goal.minute === shot.minute) &&
      ((!timed && added == null) || (goal.minuteAdded ?? 0) === (added ?? 0));
    const [event, other] = goals.filter(same);
    if (
      !event ||
      other ||
      !Number.isFinite(event.minute) ||
      review.goals.filter(same).length !== 1 ||
      (shot.period && event.period && shotPeriod(shot) !== shotPeriod(event))
    )
      return shot;
    const period = shot.period || event.period;
    const situation =
      !shot.situation && event.penalty ? "Penalty" : shot.situation;
    evidence.set(event, {
      ...event,
      player: shot.playerName || event.player,
      period,
      extra: halfOf({ ...event, period }) === "other",
      penalty: !event.ownGoal && shotSituation(situation) === "penalty",
    });
    return {
      ...shot,
      playerName: shot.playerName || event.player,
      minute: event.minute,
      minuteAdded: event.minuteAdded,
      period,
      situation,
    };
  });
  // Never replace a recorded scorer with a different player, even if an
  // unrelated attempt has no clock and all running scores were withheld.
  if (missingScore && evidence.size !== review.goals.length) return review;
  const result = reviewShots({ ...match, shots }, t, td);
  if (!missingScore || result.goals.at(-1)?.score) return result;
  const rows = timeline.rows
    .map((row) => evidence.get(row) ?? row)
    .sort(byClock);
  const updated = scoreTimeline(rows, true, timeline.extraTime);
  return {
    ...result,
    timeline: updated,
    goals: updated.rows.filter((row) => row.kind === "goal"),
    halfTime: updated.halfTime,
  };
}

export function shotWindow(
  review,
  period,
  model = "xg",
  extra = wentToExtraTime(review),
) {
  const rows = review.rows.filter(
    (row) => period === "all" || row.period === period,
  );
  const vega = model === "vega" && review.xgModel === "vega";
  const attempts = rows.map((row) => {
    const shot = review.sources.get(row.id);
    return vega ? { ...shot, xg: row.shotXg } : shot;
  });
  const timeline = xgTimeline({ ...review.match, shots: attempts });
  const [start, finish] = {
    FirstHalf: [0, 45],
    SecondHalf: [45, 90],
    ExtraTime: [90, 120],
    ExtraFirstHalf: [90, 105],
    ExtraSecondHalf: [105, 120],
  }[period] || [0, extra ? 120 : 90];
  const end = Math.max(finish, ...rows.map((row) => row.minute ?? 0));
  return { rows, timeline, start, end, finish, vega };
}

// Compare at the precision of the shots. For example, 0.62 - 0.60 is
// slightly greater than 0.02 in floating point.
export function shotTotalsDiffer(team, shots) {
  return ["home", "away"].some(
    (side) => Math.round(Math.abs(shots[side] - team[side]) * 1000) > 20,
  );
}

export function shotSumName(review, td) {
  const label = td("match.review.shotSum");
  return review?.xgModel === "vega"
    ? label + " · " + xgName(review, td)
    : label;
}

// An own goal prevents a probability replay, but it does not make the shot
// record incomplete. Check the original match before filtering its windows.
export function shotRecord(review, counts) {
  if (
    !review?.rows?.[0]?.score ||
    review.loadingShots ||
    review.rows.length !== review.sources?.size ||
    review.match.coverage?.shots === false
  )
    return null;
  const { match, rows } = review;
  const total = { home: 0, away: 0 };
  const attempts = { home: 0, away: 0 };
  const attributed = { home: 0, away: 0 };
  const countUnnamed = {};
  for (const row of rows) {
    if (row.ownGoal) continue;
    total[row.side] += row.shotXg;
    attempts[row.side]++;
    if (row.playerId) attributed[row.side]++;
  }
  if (match.coverage?.teamStatsReliable !== false) {
    for (const side of ["home", "away"]) {
      // Both readings refer to the same team count. A source may count
      // every attempt or omit those without a named player.
      const summary = match[side].shots;
      const reported = counts?.[side];
      if (
        Number.isFinite(summary) &&
        Number.isFinite(reported) &&
        summary !== reported
      )
        return null;
      const n = Number.isFinite(summary) ? summary : reported;
      if (!Number.isFinite(n)) continue;
      if (n !== attempts[side] && n !== attributed[side]) return null;
      countUnnamed[side] = n === attempts[side];
    }
  }
  return {
    total: review.xgModel ? total : null,
    counts: attempts,
    countUnnamed,
  };
}

export function shotTotals(review, counts) {
  return review?.xgModel ? shotRecord(review, counts) : null;
}

/**
 * The team xG the other pages print, when the curve's shots do not add up to it. The source
 * publishes both, measured apart: over 0.02 the reader needs to see the two (02-fiche-match.md).
 * Null when they agree, on one half (the team figure covers the match), or without both sides.
 */
export function teamXgBeside(match, { timeline }, period) {
  const team = teamXg(match);
  if (period !== "all" || !timeline.events.length || !team) return null;
  return shotTotalsDiffer(team, timeline.total) ? team : null;
}

// The event clock can count completed minutes while the shots publish the
// minute being played. The graph alone has neither periods nor player ids.
// Compare the full score progression before moving a marker or a step.
export function needsGoalClocks(chart, review) {
  const { match, goals } = review ?? {};
  return Boolean(
    chart?.goals.length &&
    !chart.live &&
    match?.status === "finished" &&
    !review.timeline &&
    goals?.length === chart.goals.length &&
    goals.at(-1)?.score === `${match.home.score}–${match.away.score}` &&
    goals.some((g, i) => minuteOf(g) !== chart.goals[i].at),
  );
}

// 90+5 and 90+6 share x=90. Compare the uncapped clocks as well.
const elapsed = (at) =>
  String(at)
    .split("+")
    .reduce((n, x) => n + Number(x), 0);

function scoringClocks(review, events) {
  if (!events?.length || !review?.goals.length || review.timeline) return null;
  const { match, goals } = review;
  if (
    match.status !== "finished" ||
    goals.at(-1).score !== `${match.home.score}–${match.away.score}`
  )
    return null;
  const { rows } = matchTimeline(events, match);
  const recorded = rows.filter((r) => r.kind === "goal");
  if (recorded.length !== goals.length) return null;
  const reds = rows.filter((r) => r.kind === "red").map(clockOf);
  const occupied = new Set(reds);
  for (const [i, shot] of goals.entries()) {
    const event = recorded[i];
    const at = minuteOf(shot),
      from = minuteOf(event);
    if (
      !shot.playerId ||
      event.playerId !== shot.playerId ||
      !SHOT_PERIODS.some(([key]) => key === shot.period) ||
      periodKey(shot.period) !== periodKey(event.period) ||
      event.side !== shot.side ||
      event.ownGoal !== shot.ownGoal ||
      shot.score !== event.score ||
      at == null ||
      from == null ||
      (at !== from && elapsed(at) !== elapsed(from) + 1) ||
      occupied.has(clockOf(event)) ||
      occupied.has(clockOf(shot))
    )
      return null;
    occupied.add(clockOf(event));
    occupied.add(clockOf(shot));
  }
  const regulation =
    recorded.findLast((e) => halfOf(e) !== "other")?.score ?? "0–0";
  if (match.regulation && match.regulation.join("–") !== regulation)
    return null;
  return { recorded, reds, regulation };
}

// Pressure has its own observations. Change only the clocks on its confirmed
// goals, even when there is no forecast. Never edit the shared event feed.
export function pressureEvents(review) {
  const { events, goals } = review;
  if (!scoringClocks(review, events)) return events;
  const ordered = events
    .filter((e) => e?.event_type === "goal" && placeOf(e) !== "penalties")
    .sort(byClock);
  if (ordered.length !== goals.length) return events;
  const positions = new Map(ordered.map((e, i) => [e, goals[i]]));
  return events.map((e) => {
    const shot = positions.get(e);
    if (!shot || minuteOf(shot) === minuteOf(e)) return e;
    return {
      ...e,
      minute: shot.minute,
      minuteAdded: shot.minuteAdded,
      minute_added: shot.minuteAdded,
    };
  });
}

export function reviewedGoalClocks(chart, review, events = review?.events) {
  if (!needsGoalClocks(chart, review)) return chart;
  const clocks = scoringClocks(review, events);
  if (!clocks) return chart;
  const { recorded, reds, regulation } = clocks;
  const { goals } = review;
  const points = new Map(chart.series.map((p) => [p.minute, p]));
  const score = (m) => points.get(m)?.score?.join("–");
  if (score(90) !== regulation) return chart;
  const occupied = new Set([...chart.reds.map((r) => r.minute), ...reds]);
  const shifted = new Set();
  const shown = [];
  const stoppage = new Map();
  for (const [i, goal] of chart.goals.entries()) {
    const shot = goals[i],
      event = recorded[i];
    const at = minuteOf(shot),
      minute = clockOf(shot),
      m = goal.minute;
    if (
      goal.side !== scoringSide(shot) ||
      shot.score !== goal.label ||
      minuteOf(event) !== goal.at ||
      clockOf(event) !== m ||
      (halfOf(event) === "other" ? m <= 90 : m > 90) ||
      score(m - 1) !== (goals[i - 1]?.score ?? "0–0") ||
      score(m) !== goal.label ||
      occupied.has(m) ||
      occupied.has(minute) ||
      shifted.has(m - 2)
    )
      return chart;
    if (minute !== m) {
      // Keep the interval, the result and the observation immediately
      // before any further goal or dismissal.
      if (
        minute !== m + 1 ||
        minute === 45 ||
        minute === 90 ||
        minute >= chart.end.minute ||
        occupied.has(minute + 1) ||
        score(minute) !== goal.label ||
        (chart.extra && m === 91)
      )
        return chart;
      shifted.add(m);
    }
    if (typeof at === "string") stoppage.set(minute, at + "′");
    shown.push({ ...goal, at, minute, modelMinute: m });
  }

  // Hold the pre-goal score until the displayed minute. Move both ends
  // of the vertical step together, keeping the model's original from/to.
  const series = chart.series.map((p) => {
    const label = stoppage.get(p.minute);
    if (label) return { ...p, label };
    if (shifted.has(p.minute) || shifted.has(p.minute - 1))
      return { ...points.get(p.minute - 1), minute: p.minute };
    return p;
  });
  const lines = chart.lines
    .filter((p) => !shifted.has(p.minute - 1))
    .map((p) => (shifted.has(p.minute) ? { ...p, minute: p.minute + 1 } : p));
  return { ...chart, goals: shown, lines, series };
}

function scoringSide(goal) {
  return goal.ownGoal ? (goal.side === "home" ? "away" : "home") : goal.side;
}

// A probability observation is per minute. Attribute the change only when the
// score, minute and beneficiary unambiguously identify one goal, or the last
// of one side's goals in the same minute, which then shows their common change.
export function goalChanges(goals, chart) {
  const changes = new Map();
  if (!chart?.goals?.length) return changes;
  for (const goal of goals) {
    if (!goal.score || !Number.isFinite(goal.minute)) continue;
    const minute = clockOf(goal);
    const events = chart.goals.filter((e) => e.minute === minute);
    if (!events.length || chart.reds?.some((e) => e.minute === minute))
      continue;
    const event = events.at(-1);
    const side = scoringSide(goal);
    if (
      event.label === goal.score &&
      events.every((e) => e.side === side) &&
      probability(event.from) &&
      probability(event.to)
    )
      changes.set(goal.id, event);
  }
  return changes;
}

/** The players sent off, from the events already read; a card without its player is left out. */
export function sentOff({ events, match }) {
  return events?.length
    ? matchTimeline(events, match).rows.filter(
        (row) => row.kind === "red" && row.player && row.minute != null,
      )
    : [];
}

/** A share of chances in percent. Neither 0 nor 100 before the end: nothing is settled yet. */
const percent = (share) => Math.min(99, Math.max(1, Math.round(share * 100)));
/** From this share of chances, a lead that did not last is worth telling. */
const COMMANDING = 0.6;
/**
 * A finished match in a few facts for the sentence above its curve: the lead that did not last (`led`), else where the
 * winner started (`start`); the players sent off; then the winner's goal that weighed most (`kind` "turn" when it took
 * it from under one chance in two to over it, else "main"), or the goal that levelled a draw ("level").
 * Null without a curve or a goal.
 */
export function matchStory(review, chart, changes) {
  const { match, goals } = review;
  if (!chart?.series?.length || !goals.length) return null;
  const { home, away } = match;
  const winner =
    home.score === away.score
      ? null
      : home.score > away.score
        ? "home"
        : "away";
  let led = null;
  for (const side of ["home", "away"]) {
    if (side === winner) continue;
    for (const p of chart.series) {
      const own = p.score?.[side === "home" ? 0 : 1],
        their = p.score?.[side === "home" ? 1 : 0];
      if (own > their && p[side] >= COMMANDING && p[side] > (led?.at ?? 0))
        led = { at: p[side], side, score: `${own}–${their}`, minute: p.minute };
    }
  }
  const gain = (goal) => changes.get(goal.id).to - changes.get(goal.id).from;
  const goal = winner
    ? goals
        .filter((g) => scoringSide(g) === winner && changes.has(g.id))
        .sort((a, b) => gain(b) - gain(a))[0]
    : goals.at(-1);
  const change = winner && goal && changes.get(goal.id);
  return {
    led: led && {
      side: led.side,
      score: led.score,
      share: percent(led.at),
      minute: led.minute,
    },
    start:
      !led && winner
        ? { side: winner, share: percent(chart.series[0][winner]) }
        : null,
    reds: sentOff(review),
    goal: goal ?? null,
    ...(goal && !winner && { kind: "level" }),
    ...(change && {
      side: winner,
      from: percent(change.from),
      to: percent(change.to),
      kind: change.from < 0.5 && change.to >= 0.5 ? "turn" : "main",
    }),
  };
}

// Convolve independent Bernoulli attempts. Keep full precision and the
// complete score support until the final 5+ display bins.
function distribution(attempts) {
  const mass = [1];
  for (const p of attempts) {
    mass.push(0);
    for (let i = mass.length - 1; i > 0; i--)
      mass[i] = mass[i] * (1 - p) + mass[i - 1] * p;
    mass[0] *= 1 - p;
  }
  return mass;
}

const sameClock = (row, shot) =>
  row.period === shot.period &&
  row.minute === shot.minute &&
  (row.minuteAdded ?? 0) === (shot.minuteAdded ?? 0);

export function replayShots(
  review,
  counts,
  excluded = [],
  byPossession = false,
) {
  return replayExcept(
    review,
    counts,
    (row) => excluded.includes(row.situationKey),
    byPossession,
  );
}

// Remove the minute on both sides. A full event feed and a reconciled score
// are still required. This is a fixed-shot sensitivity, not a match forecast.
export function replayWithoutMinute(review, counts, shot) {
  if (
    !Number.isFinite(shot?.minute) ||
    !review?.rows?.some((row) => row.id === shot.id && sameClock(row, shot))
  )
    return null;
  return replayExcept(review, counts, (row) => sameClock(row, shot));
}

function replayExcept(review, counts, skip, byPossession = false) {
  if (
    !review?.xgModel ||
    !counts ||
    review.rows[0]?.score == null ||
    review.rows.some((r) => r.ownGoal)
  )
    return null;
  // Check coverage against all recorded attempts before applying an analyst's
  // filter. Only the remaining goals belong to the filtered scoreline.
  const recorded = { home: 0, away: 0 };
  const attempts = { home: [], away: [] };
  const goals = { home: 0, away: 0 };
  for (const row of review.rows) {
    recorded[row.side]++;
    if (skip(row)) continue;
    attempts[row.side].push(row.shotXg);
    if (row.goal) goals[row.side]++;
  }
  if (
    recorded.home !== counts.home ||
    recorded.away !== counts.away ||
    (!attempts.home.length && !attempts.away.length)
  )
    return null;
  const total = { home: 0, away: 0 };
  for (const side of ["home", "away"])
    total[side] = attempts[side].reduce((a, b) => a + b, 0);
  // Rebounds depend on the earlier attempt missing. Retain raw xG and
  // count a maximum of one goal per reconstructed possession in the grid.
  let chances = attempts,
    possessionStats = null;
  if (byPossession) {
    possessionStats = {};
    chances = {};
    for (const side of ["home", "away"]) {
      const blocks = new Map();
      let npxg = 0;
      for (const row of review.rows) {
        if (row.side !== side || skip(row)) continue;
        if (!Number.isInteger(row.chain) || !probability(row.shotXg))
          return null;
        const block = blocks.get(row.chain) ?? { miss: 1, xg: 0, goals: 0 };
        block.miss *= 1 - row.shotXg;
        block.xg += row.shotXg;
        block.goals += Number(!!row.goal);
        if (block.goals > 1) return null;
        if (!/penalty/i.test(row.situationKey)) npxg += row.shotXg;
        blocks.set(row.chain, block);
      }
      const list = [...blocks.values()];
      chances[side] = list.map((b) => 1 - b.miss);
      const adjusted = chances[side].reduce((n, v) => n + v, 0);
      possessionStats[side] = {
        npxg,
        count: list.length,
        adjusted,
        average: list.length ? total[side] / list.length : null,
        peak: total[side]
          ? (100 * Math.max(...list.map((b) => b.xg))) / total[side]
          : null,
      };
    }
  }
  const home = distribution(chances.home),
    away = distribution(chances.away);
  const { home: actualHome, away: actualAway } = goals;
  const result = {
    home: 0,
    draw: 0,
    away: 0,
    total,
    goals,
    counts: { home: attempts.home.length, away: attempts.away.length },
    ...(possessionStats ? { possessionStats } : {}),
    actual: {
      score: `${actualHome}–${actualAway}`,
      probability: home[actualHome] * away[actualAway],
    },
    likely: [],
    matrix: Array.from({ length: 6 }, () => Array(6).fill(0)),
  };
  home.forEach((p, h) =>
    away.forEach((q, a) => {
      const mass = p * q;
      const outcome = h > a ? "home" : h < a ? "away" : "draw";
      result[outcome] += mass;
      // Rank exact scores before grouping the tails into the matrix's 5+ cells.
      const likely = result.likely;
      if (mass > 0 && (likely.length < 5 || mass > likely[4].probability)) {
        likely.push({ score: `${h}–${a}`, probability: mass, outcome });
        likely.sort((a, b) => b.probability - a.probability);
        if (likely.length > 5) likely.pop();
      }
      result.matrix[Math.min(5, h)][Math.min(5, a)] += mass;
    }),
  );
  result.mode = { ...result.likely[0] };
  return result;
}

// Both feeds attack to the right, with y increasing upwards. Rotate the
// visitors into stadium coordinates and combine each 2x2 block once.
export function activityCell(x, y, side) {
  const col = Math.floor(x / 2);
  const row = Math.floor(y / 2);
  return side === "home" ? (5 - row) * 8 + col : row * 8 + 7 - col;
}

export function sharedActivity(heat) {
  const { grid, teams } = heat ?? {};
  if (grid?.frame !== "acting_ltr" || grid.length !== 16 || grid.width !== 12)
    return null;
  const cells = Array.from({ length: 48 }, () => ({ home: 0, away: 0 }));
  for (const side of ["home", "away"]) {
    const source = teams?.find((team) => team.side === side)?.cells;
    if (!source?.length) return null;
    for (const [x, y, n] of source) {
      if (
        !Number.isInteger(x) ||
        !Number.isInteger(y) ||
        x < 0 ||
        x >= 16 ||
        y < 0 ||
        y >= 12 ||
        !Number.isFinite(n) ||
        n < 0
      )
        return null;
      const idx = activityCell(x, y, side);
      cells[idx][side] += n;
    }
  }
  return cells;
}

// Validate coverage against the match before splitting it into halves. Some
// feeds have consistent match totals but allocate attempts to different halves.
export function comparableShots(review, windowed, totals) {
  if (!totals || review.match.coverage?.shots === false || review.loadingShots)
    return null;
  const total_shots = { home: 0, away: 0 };
  const ShotsOnTarget = { home: 0, away: 0 };
  let targetsKnown = true;
  for (const side of ["home", "away"]) {
    const counted = review.rows.filter((r) => r.side === side && !r.ownGoal);
    if (counted.length !== totals[side]) return null;
    for (const row of windowed.rows) {
      if (row.side !== side || row.ownGoal) continue;
      total_shots[side]++;
      if (row.onTarget == null) targetsKnown = false;
      else if (row.onTarget) ShotsOnTarget[side]++;
    }
  }
  return { total_shots, ShotsOnTarget: targetsKnown ? ShotsOnTarget : null };
}

// The event feed has no possession id. Compare shots sharing the same clock
// and club without inferring a single attack or multiplying their chances.
export function chanceMinute(windowed, shot) {
  if (!shot || shot.ownGoal || !Number.isFinite(shot.minute)) return null;
  const attempts = windowed.rows.filter(
    (r) => r.side === shot.side && !r.ownGoal,
  );
  const moment = attempts.filter((r) => sameClock(r, shot));
  const field = windowed.vega ? "shotXg" : "xg";
  if (
    moment.length < 2 ||
    !attempts.every(
      (row) => Number.isFinite(row[field]) && Number.isFinite(row.minute),
    )
  )
    return null;
  const total = windowed.timeline.total[shot.side];
  if (!(total > 0)) return null;
  const xg = moment.reduce((v, r) => v + r[field], 0);
  return { count: moment.length, xg, share: Math.round((100 * xg) / total) };
}

/** `total`: the totals on show beside it. */
export function creationComparison(replay, total = replay?.total) {
  if (!replay || !total) return null;
  const { counts } = replay;
  const gap = Math.round(total.home * 100) - Math.round(total.away * 100);
  const shots = counts.home - counts.away;
  // The shots' own sum says the same, or the chances drawn beside the sentence would contradict it.
  const summed = replay.total ? replay.total.home - replay.total.away : gap;
  if (!(shots * gap < 0) || !(summed * gap > 0)) return null;
  return {
    side: gap > 0 ? "home" : "away",
    gap: Math.abs(gap) / 100,
    fewer: Math.abs(shots),
  };
}
