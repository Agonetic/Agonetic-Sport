/**
 * The figures of the Scouting tab of a player's page: his shots, each with the score of the match at that moment,
 * what an average finisher would have scored from the same chances, and his part of his team's chances.
 */
import { shotPosition, shotSituation } from "./season-shots.js";

const ORDER = {
  first_half: 1,
  second_half: 2,
  first_half_extra: 3,
  second_half_extra: 4,
};
const FEET = { left_foot: "left", right_foot: "right", header: "head" };
const time = (shot) => [
  ORDER[shot.period],
  shot.minute ?? 0,
  shot.minuteAdded ?? 0,
];
const inOrder = (a, b) => {
  const x = time(a),
    y = time(b);
  return x[0] - y[0] || x[1] - y[1] || x[2] - y[2];
};
const zoneOf = ({ x, y }) => {
  const wide = Math.abs(y - 34);
  if (x >= 99.5 && wide <= 9.16) return "six";
  return x >= 88.5 && wide <= 20.16 ? "box" : "out";
};

/** His matches of a season in order, each with his shots, his team's and the opponent. Shoot-outs are left out. */
export function scoutingGames(matches, rows, playerId) {
  const played = new Map(
    (rows || []).filter((r) => r.minutes > 0).map((r) => [r.matchId, r]),
  );
  return (matches || [])
    .filter((m) => played.has(m.id))
    .sort((a, b) =>
      String(a.timeUtc || a.date).localeCompare(String(b.timeUtc || b.date)),
    )
    .map((match) => {
      const row = played.get(match.id);
      const own = match.home.id === row.teamId ? match.home : match.away;
      const opponent = own === match.home ? match.away : match.home;
      const score = { [own.id]: 0, [opponent.id]: 0 };
      const shots = [];
      for (const shot of (match.shots || [])
        .filter((s) => ORDER[s.period])
        .sort(inOrder)) {
        if (!shot.isOwnGoal) {
          const at = shotPosition(shot);
          const spot = at && { x: at.x * 105, y: at.y * 68 };
          shots.push({
            id: shot.id,
            matchId: match.id,
            mine: shot.playerId === playerId,
            team: shot.teamId === own.id,
            playerId: shot.playerId,
            playerName: shot.playerName,
            minute: shot.minute,
            added: shot.minuteAdded || 0,
            spot,
            zone: spot && zoneOf(spot),
            xg: Number.isFinite(shot.xg) ? shot.xg : 0,
            goal: shot.isGoal === true,
            framed:
              shot.isGoal === true ||
              (shot.isOnTarget === true && !shot.isBlocked),
            body: FEET[shot.shotType] || "other",
            situation: shotSituation(shot.situation),
            lead: Math.sign(score[own.id] - score[opponent.id]),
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
      return { id: match.id, match, row, own, opponent, shots };
    });
}

export const SHOT_FILTERS = {
  all: (s) => s.situation !== "penalty",
  left: (s) => s.body === "left",
  right: (s) => s.body === "right",
  head: (s) => s.body === "head",
  open: (s) => ["regularPlay", "individual", "throwIn"].includes(s.situation),
  counter: (s) => s.situation === "fastBreak",
  dead: (s) => ["corner", "setPiece", "freeKick"].includes(s.situation),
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

export const sumOf = (list, value) =>
  list.reduce((total, item) => total + (value(item) || 0), 0);
export const totalsOf = (shots) => {
  const goals = shots.filter((s) => s.goal).length,
    xg = sumOf(shots, (s) => s.xg);
  return {
    shots: shots.length,
    goals,
    xg,
    each: shots.length ? xg / shots.length : null,
    framed: shots.filter((s) => s.framed).length,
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
  const chances = shots.reduce((p, s) => withShot(p, s.xg), [1]);
  const above = goals >= xg;
  const share = (
    above ? chances.slice(goals) : chances.slice(0, goals + 1)
  ).reduce((a, b) => a + b, 0);
  return { above, share };
}

/** Goals minus xG shot after shot, with the band that holds eight average finishers in ten. */
export function finishingRun(shots) {
  let chances = [1],
    value = 0,
    expected = 0;
  const points = [{ value: 0, low: 0, high: 0 }];
  for (const shot of shots) {
    value += (shot.goal ? 1 : 0) - shot.xg;
    expected += shot.xg;
    chances = withShot(chances, shot.xg);
    let sum = 0,
      low = null,
      high = chances.length - 1;
    for (let goals = 0; goals < chances.length; goals++) {
      sum += chances[goals];
      if (low === null && sum >= 0.1) low = goals;
      if (sum >= 0.9) {
        high = goals;
        break;
      }
    }
    points.push({ value, low: low - expected, high: high - expected, shot });
  }
  return points;
}

/** The players of his team by the chances they had in his matches, penalties left out. */
export function teamShooters(games) {
  const by = new Map();
  for (const game of games)
    for (const shot of game.shots) {
      if (!shot.team || shot.situation === "penalty") continue;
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
