/**
 * The ball of a finished match, action after action (/api/matches/{id}/advanced/actions, Plus), on the Board's clock:
 * legs from one touch to the next, in metres on a pitch where the home side attacks to the right.
 */
import { onBoard } from "./match-board.js";

const metres = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);
/** An action's place, in hundredths of the pitch towards the goal its side attacks. */
const spotOf = (x, y, side) => onBoard({ x: 1.05 * x, y: 0.68 * y }, side);

const HALF = { 1: [0, 45], 2: [45, 90], 3: [90, 105], 4: [105, 120] };
/** An action's second on the Board's line, before it is tied to the shots: added time takes the room `boardClock` gives it. */
function lineOf({ period, at }, extra) {
  const [from, to] = HALF[period];
  const minute = Math.max(from, at / 60);
  if (minute <= to) return minute;
  return (
    to +
    (period % 2 || (period === 2 && extra)
      ? Math.min(0.9, (minute - to) * 0.1)
      : (minute - to) * 0.3)
  );
}

/**
 * Each action's time on the Board. The Board reads a shot at the minute the match gives it, so the actions between two
 * shots are spread between those two minutes: the ball is struck when the shot appears. Always later than the one before.
 */
function timesOf(actions, minutes, end) {
  const extra = actions.some((step) => step.period > 2);
  const lines = actions.map((step) => lineOf(step, extra));
  const ties = [[-1, 0, 0]];
  actions.forEach((step, i) => {
    const at = step.kind === "shot" ? minutes.get(String(step.id)) : undefined;
    const [, line, tied] = ties.at(-1);
    if (at !== undefined && at >= tied && lines[i] >= line)
      ties.push([i, lines[i], at]);
  });
  // Reserve time for the last leg even if actions continue past the board's final minute.
  ties.push([actions.length, Math.max(end, lines.at(-1) + 0.05), end]);
  let tie = 1,
    last = -1;
  return lines.map((line, i) => {
    while (i > ties[tie][0]) tie++;
    const [, from, start] = ties[tie - 1],
      [, to, stop] = ties[tie];
    const at =
      i === ties[tie][0]
        ? stop
        : start +
          (to > from ? (line - from) / (to - from) : 0) * (stop - start);
    last = Math.max(last + 1e-5, at);
    return last;
  });
}

const FLIGHT = 150;
/** The legs of the ball in order: a pass or a shot, then the run with it to the next touch. `ms`: how long it is shown. */
export function ballTrack(actions, moments, end) {
  if (!actions?.length) return null;
  const shots = new Map(
    moments
      .filter((m) => m.kind === "shot" || m.kind === "goal")
      .map((m) => [String(m.id), m]),
  );
  const minutes = new Map([...shots].map(([id, m]) => [id, m.at]));
  const times = timesOf(actions, minutes, end);
  const legs = [],
    starts = [];
  const flightOf = (step, previousEnd) => {
    const shot = step.kind === "shot" && shots.get(String(step.id));
    if (shot?.ownGoal) {
      const line = { x: step.side === "home" ? 0 : 105, y: 34 };
      return { from: previousEnd ?? line, to: line };
    }
    const from = spotOf(step.x, step.y, step.side);
    if (shot?.to) return { from, to: onBoard(shot.to, step.side) };
    return {
      from,
      to: step.ex == null ? from : spotOf(step.ex, step.ey, step.side),
    };
  };
  actions.forEach((step, i) => {
    const { from, to } = flightOf(step, legs.at(-1)?.to);
    const next = actions[i + 1];
    const until = next ? times[i + 1] : Math.max(end, times[i] + 1e-5);
    const length = metres(from, to);
    const own = {
      seq: i,
      chain: step.chain,
      side: step.side,
      player: step.player,
      name: step.name,
      kind: step.kind,
      goal: step.goal === true,
      ok: step.ok,
    };
    const flight = FLIGHT + 9 * length;
    let run = 0,
      goal = null;
    if (next) {
      goal = flightOf(next, to).from;
      run = Math.min(480, 16 * metres(to, goal));
    }
    const turn = times[i] + ((until - times[i]) * flight) / (flight + run);
    starts.push(legs.length);
    legs.push({
      ...own,
      at: times[i],
      from,
      to,
      ms: flight,
      // Who the ball goes to runs to where it lands.
      toward:
        step.ok && length > 1 && next?.side === step.side ? next.player : null,
    });
    if (run)
      legs.push({
        ...own,
        at: turn,
        from: to,
        to: goal,
        ms: run,
        kind: "run",
        goal: false,
        // The ball out of play, or won by the other side somewhere else: it moves, nobody runs with it.
        loose: next.chain !== step.chain || next.side !== step.side,
        player: next.side === step.side ? next.player : null,
        name: next.side === step.side ? next.name : "",
        toward: null,
      });
  });
  return { legs, starts, end: Math.max(end, legs.at(-1).at + 1e-5) };
}

const untilOf = ({ legs, end }, i) => legs[i + 1]?.at ?? end;
/** The leg under way at a time, -1 before the first. */
export function legAt({ legs }, now) {
  let low = 0,
    high = legs.length;
  while (low < high) {
    const middle = (low + high) >> 1;
    if (legs[middle].at <= now) low = middle + 1;
    else high = middle;
  }
  return low - 1;
}
/** Where the ball is on its leg. */
export function ballAt(track, now) {
  const i = legAt(track, now);
  if (i < 0) return null;
  const leg = track.legs[i];
  const span = untilOf(track, i) - leg.at;
  const part = span > 0 ? Math.max(0, Math.min(1, (now - leg.at) / span)) : 1;
  return {
    i,
    leg,
    x: leg.from.x + (leg.to.x - leg.from.x) * part,
    y: leg.from.y + (leg.to.y - leg.from.y) * part,
  };
}
/** The clock after `ms` of play from a time: each leg lasts its own length, whatever the match's clock did. */
export function playOn(track, now, ms) {
  let i = legAt(track, now),
    at = now,
    left = ms;
  if (i < 0) return track.legs[0].at;
  while (left > 0 && i < track.legs.length) {
    const from = track.legs[i].at,
      until = untilOf(track, i);
    const rate = (until - from) / track.legs[i].ms;
    const rest = (until - at) / rate;
    if (rest > left) return at + left * rate;
    left -= rest;
    at = until;
    i++;
  }
  return at;
}

/** Where each player last touched the ball, or is receiving it, once leg `i` is under way: a Map by player. */
export function lastTouches({ legs }, i) {
  const places = new Map();
  if (legs[i]?.toward) places.set(legs[i].toward, legs[i].to);
  for (let k = i; k >= 0; k--) {
    const { player, kind, from, to } = legs[k];
    if (player && !places.has(player))
      places.set(player, kind === "run" ? to : from);
    if (places.size >= 32) break;
  }
  return places;
}

/** The legs of the move under way, the newest last. */
export function trailOf({ legs }, i, most = 9) {
  const trail = [];
  for (let k = i; k >= 0 && trail.length < most; k--) {
    if (legs[k].chain !== legs[i].chain) break;
    if (!legs[k].loose) trail.unshift(legs[k]);
  }
  return trail;
}

/** Each goal's move, from its first touch: its legs, its passes, its length in seconds and when to replay it from. */
export function goalMoves(track, finishes) {
  return (finishes || [])
    .filter(({ row }) => row.goal && !row.ownGoal)
    .map(({ id, row, steps, end }) => {
      const first = track.starts[steps[0].seq],
        last = track.starts[end.seq];
      return {
        id,
        row,
        side: end.side,
        legs: track.legs.slice(first, last + 1).filter((leg) => !leg.loose),
        passes: steps.filter((s) => ["pass", "corner"].includes(s.kind) && s.ok)
          .length,
        seconds: end.at - steps[0].at,
        from: track.legs[first].at,
      };
    });
}
