/**
 * The figures of the Scouting tab of a player's page: his shots, each with the score of the match at that moment,
 * what an average finisher would have scored from the same chances, and his part of his team's chances.
 */
import {
  shotPosition,
  shotSituation,
  shotOnTarget,
  shotPeriod,
  SHOOTOUT,
} from "./match-shots.js";
import { byPeriod, halfOf, periodRank } from "./match-clock.js";

const FEET = { left_foot: "left", right_foot: "right", header: "head" };
const zoneOf = ({ x, y }) => {
  const wide = Math.abs(y - 34);
  if (x >= 99.5 && wide <= 9.16) return "six";
  return x >= 88.5 && wide <= 20.16 ? "box" : "out";
};

/** His matches of a season in order, each with his shots, his team's and the opponent. Shoot-outs are left out. */
export function scoutingGames(matches, rows, playerId) {
  const played = new Map(
    (rows || [])
      .filter((r) => r.minutes > 0 && (!r.playerId || r.playerId === playerId))
      .map((r) => [r.matchId, r]),
  );
  return (matches || [])
    .filter((m) => {
      const team = played.get(m.id)?.teamId;
      return team && (m.home?.id === team || m.away?.id === team);
    })
    .sort((a, b) =>
      String(a.timeUtc || a.date).localeCompare(String(b.timeUtc || b.date)),
    )
    .map((match) => {
      const row = played.get(match.id);
      const own = match.home.id === row.teamId ? match.home : match.away;
      const opponent = own === match.home ? match.away : match.home;
      const score = { [own.id]: 0, [opponent.id]: 0 };
      const shots = [];
      const attemptsInOrder = (match.shots || [])
        .filter((shot) => shotPeriod(shot) !== SHOOTOUT)
        .sort(byPeriod);
      const goals = attemptsInOrder.filter(
        (shot) => shot.isGoal || shot.isOwnGoal,
      );
      for (const shot of attemptsInOrder) {
        if (!shot.isOwnGoal) {
          // A known half can order a goal even when its minute is missing.
          const uncertain = goals.some(
            (g) =>
              g !== shot &&
              (!Number.isFinite(shot.minute) || !Number.isFinite(g.minute)) &&
              (!halfOf(shot) ||
                !halfOf(g) ||
                periodRank(shot) === periodRank(g)),
          );
          const at = shotPosition(shot);
          const spot = at && { x: at.x * 105, y: at.y * 68 };
          shots.push({
            id: shot.id,
            matchId: match.id,
            mine: shot.playerId === playerId && shot.teamId === own.id,
            team: shot.teamId === own.id,
            playerId: shot.playerId,
            playerName: shot.playerName,
            minute: shot.minute,
            minuteAdded: shot.minuteAdded ?? shot.minute_added,
            period: shot.period,
            spot,
            zone: spot && zoneOf(spot),
            xg:
              Number.isFinite(shot.xg) && shot.xg >= 0 && shot.xg <= 1
                ? shot.xg
                : null,
            goal: shot.isGoal === true,
            framed: shotOnTarget(shot),
            body: FEET[shot.shotType] || "other",
            situation: shotSituation(shot.situation),
            lead: uncertain
              ? null
              : Math.sign(score[own.id] - score[opponent.id]),
            mouth:
              Number.isFinite(shot.goalCrossedY) &&
              Number.isFinite(shot.goalCrossedZ)
                ? { y: shot.goalCrossedY, z: shot.goalCrossedZ }
                : null,
          });
        }
        if (shot.isGoal || shot.isOwnGoal) {
          const against = shot.teamId === own.id ? opponent.id : own.id;
          score[shot.isOwnGoal ? against : shot.teamId] += 1;
        }
      }
      // A final score that the shots do not add up to: when the goals came is unknown.
      const told =
        score[own.id] === own.score && score[opponent.id] === opponent.score;
      if (!told) for (const shot of shots) shot.lead = null;
      // A player with zero attempts and a player without a shot feed are different cases.
      const attempts = shots.filter((shot) => shot.mine);
      const possibleTargets = attempts.filter((s) => s.framed !== false).length;
      const measured =
        match.coverage?.shots !== false &&
        (shots.length > 0 || row.shots === 0) &&
        (!Number.isInteger(row.shots) || attempts.length === row.shots) &&
        !(row.shotsOnTarget > possibleTargets) &&
        !(possibleTargets === 0 && row.xgot > 0) &&
        !(attempts.length === 0 && row.xg > 0) &&
        !(row.goals > attempts.filter((s) => s.goal).length) &&
        !(row.npxg > 0 && !attempts.some(SHOT_FILTERS.all));
      return { id: match.id, match, row, own, opponent, shots, measured };
    });
}

export const SHOT_FILTERS = {
  all: (s) => s.situation !== "penalty",
  left: (s) => s.body === "left",
  right: (s) => s.body === "right",
  head: (s) => s.body === "head",
  open: (s) => ["regularPlay", "individual"].includes(s.situation),
  counter: (s) => s.situation === "fastBreak",
  dead: (s) =>
    ["corner", "setPiece", "freeKick", "throwIn"].includes(s.situation),
  six: (s) => s.zone === "six",
  box: (s) => s.zone === "box",
  out: (s) => s.zone === "out",
  ahead: (s) => s.lead === 1,
  level: (s) => s.lead === 0,
  behind: (s) => s.lead === -1,
  penalty: (s) => s.situation === "penalty",
};
/** Every filter but its own leaves the penalties out. */
export const passes = (key) =>
  key === "penalty"
    ? SHOT_FILTERS.penalty
    : (shot) => shot.situation !== "penalty" && SHOT_FILTERS[key](shot);

// Sum at full precision. Ignore floating-point noise at equality in both the verdict and the chart.
const expectedGoals = (sum, goals) =>
  Math.abs(sum - goals) < 1e-12 ? goals : sum;
export const totalsOf = (shots) => {
  const goals = shots.filter((s) => s.goal).length,
    xg = shots.every((s) => Number.isFinite(s.xg))
      ? expectedGoals(
          shots.reduce((sum, s) => sum + s.xg, 0),
          goals,
        )
      : null;
  return {
    shots: shots.length,
    goals,
    xg,
    each: shots.length && xg != null ? xg / shots.length : null,
    framed: shots.some((s) => s.framed == null)
      ? null
      : shots.filter((s) => s.framed).length,
  };
};

/** One more shot in the chances of 0, 1, 2… goals. */
export const withShot = (chances, xg) => {
  const next = new Array(chances.length + 1).fill(0);
  chances.forEach((p, goals) => {
    next[goals] += p * (1 - xg);
    next[goals + 1] += p * xg;
  });
  return next;
};

/** How often an average finisher scores as many goals (or as few, below the chances) from the same shots. */
export function averageFinisher(shots) {
  if (shots.length < 10) return null;
  const { goals, xg } = totalsOf(shots);
  if (xg == null) return null;
  const chances = shots.reduce((p, s) => withShot(p, s.xg), [1]);
  const above = goals >= xg;
  const share = (
    above ? chances.slice(goals) : chances.slice(0, goals + 1)
  ).reduce((a, b) => a + b, 0);
  return { above, share };
}

/** Goals minus xG shot after shot, with the band that holds eight average finishers in ten. */
export function finishingRun(shots) {
  if (shots.some((shot) => !Number.isFinite(shot.xg))) return null;
  let chances = [1],
    scored = 0,
    expected = 0;
  const points = [{ value: 0, low: 0, high: 0 }];
  for (const shot of shots) {
    if (shot.goal) scored++;
    expected += shot.xg;
    chances = withShot(chances, shot.xg);
    // Keep an inclusive decile inclusive after repeated floating-point additions.
    const tolerance = chances.length * Number.EPSILON;
    let sum = 0,
      low = null,
      high = chances.length - 1;
    for (let goals = 0; goals < chances.length; goals++) {
      sum += chances[goals];
      if (low === null && sum >= 0.1 - tolerance) low = goals;
      if (sum >= 0.9 - tolerance) {
        high = goals;
        break;
      }
    }
    points.push({
      value: scored - expectedGoals(expected, scored),
      low: low - expected,
      high: high - expected,
      shot,
    });
  }
  return points;
}

/** The players of his team by the chances they had in his matches, penalties left out. */
export function teamShooters(games) {
  const by = new Map();
  for (const game of games)
    for (const shot of game.shots) {
      if (!shot.team || !shot.playerId || shot.situation === "penalty")
        continue;
      const row = by.get(shot.playerId) || {
        id: shot.playerId,
        name: shot.playerName,
        mine: shot.mine,
        shots: [],
      };
      row.shots.push(shot);
      by.set(shot.playerId, row);
    }
  return [...by.values()]
    .map(({ shots, ...row }) => ({ ...row, ...totalsOf(shots) }))
    .sort((a, b) => b.xg - a.xg);
}
