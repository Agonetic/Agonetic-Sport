import { matchTimeline } from "./match-gaps.js";
import { teamXg, xgApart } from "./match-xg.js";
import { withoutCompanionReds } from "../../../shared/player-discipline.js";
/**
 * What the Board of a finished match shows at a minute: who is on the pitch and where, the score, the shots taken so
 * far, the win probability and the xG. Everything is read at one clock (`boardClock`), the added time after its half.
 */
const half = (period) => {
  const key = String(period || "")
    .toLowerCase()
    .replaceAll("_", "");
  if (key.includes("extra")) return key.includes("first") ? 3 : 4;
  return key.includes("first") ? 1 : key.includes("second") ? 2 : 0;
};

/** A minute on the board's line: 45+3 stays before the second half, 90+10 goes past the 90th. */
export function boardClock(
  { minute, minuteAdded, minute_added, period },
  extra = false,
) {
  if (!Number.isFinite(minute)) return null;
  const part = half(period),
    end = { 1: 45, 2: 90, 3: 105, 4: 120 }[part] ?? Infinity;
  const added =
    minuteAdded || minute_added || (minute > end ? minute - end : 0);
  if (part === 2 && minute <= 45) return 45.95;
  if (part >= 3 && minute <= 90) return 90.95;
  if (part === 1 || part === 3 || (part === 2 && extra))
    return Math.min(minute, end) + Math.min(0.9, added * 0.1);
  return Math.min(minute, end) + added * 0.3;
}

const CARDS = { yellowcard: "yellow", secondyellow: "red", redcard: "red" };

export function boardExtraTime(review, events, past) {
  const extra = (row) => half(row?.period) >= 3;
  return Boolean(
    past?.extraTime ||
    review?.timeline?.extraTime ||
    review?.rows?.some(extra) ||
    events?.some(extra),
  );
}

// Use the same settled timeline as the summary when shots are absent or cannot account for the score.
// Never count a goal in both families, or claim a shot location for a goal from the event log.
function attemptsOf(match, review, events) {
  const rows = review?.rows || [];
  const score = rows.findLast((row) => row.goal)?.score;
  if (score || !(match.home.score || match.away.score)) return rows;
  const timeline = review?.timeline || matchTimeline(events, match);
  const goals = timeline.rows.filter((row) => row.kind === "goal");
  if (
    !goals.length ||
    !goals.every((row) => row.score && Number.isFinite(row.minute))
  )
    return rows;
  return [
    ...rows.filter((row) => !row.goal),
    ...goals.map((row) => ({
      ...row,
      goal: true,
      fromEvent: true,
      id: "goal-" + row.id,
    })),
  ];
}

/** The moments of the match in order: shots and goals from the review, cards and changes from the events. */
export function boardMoments(
  match,
  review,
  events,
  extra = boardExtraTime(review, events),
) {
  const sideOf = (id) =>
    id == null
      ? null
      : id === match.away.id
        ? "away"
        : id === match.home.id
          ? "home"
          : null;
  const moments = [];
  for (const row of attemptsOf(match, review, events)) {
    const at = boardClock(row, extra);
    if (at === null) continue;
    const shot = (!row.fromEvent && review?.sources?.get(row.id)) || {};
    moments.push({
      id: row.id,
      fromEvent: row.fromEvent,
      kind: row.goal ? "goal" : "shot",
      at,
      minute: row.minute,
      period: row.period,
      added: row.minuteAdded || 0,
      side: row.side,
      gains: row.ownGoal ? (row.side === "home" ? "away" : "home") : row.side,
      ownGoal: row.ownGoal,
      playerId: row.playerId,
      name: row.player,
      xg: row.shotXg,
      xgot: row.xgot,
      framed: row.onTarget ?? null,
      insideBox: shot.insideBox ?? null,
      outcome: row.outcome,
      detail: [row.situation, row.body].filter(Boolean),
      score: row.score,
      from:
        !row.ownGoal && Number.isFinite(shot.x) && Number.isFinite(shot.y)
          ? { x: shot.x, y: shot.y }
          : null,
      to:
        shot.isBlocked && Number.isFinite(shot.blockedX)
          ? { x: shot.blockedX, y: shot.blockedY }
          : Number.isFinite(shot.goalY)
            ? { x: 105, y: shot.goalY }
            : null,
    });
  }
  withoutCompanionReds(events || []).forEach((event, i) => {
    const kind = CARDS[event.event_type]
      ? "card"
      : event.event_type === "substitution"
        ? "change"
        : null;
    const at = boardClock(event, extra);
    // A card without a player went to the bench's staff: no figure of the match counts it.
    const side = sideOf(event.team_id);
    if (!kind || at === null || !event.player?.id || !side) return;
    moments.push({
      id: `event-${i}`,
      kind,
      at,
      minute: event.minute,
      period: event.period,
      added: event.minute_added || 0,
      side,
      card: CARDS[event.event_type],
      playerId: event.player?.id,
      name: event.player?.name,
      imageUrl: event.player?.image_url,
      cameOn: event.sub_in_player?.name
        ? {
            id: event.sub_in_player.id,
            name: event.sub_in_player.name,
            imageUrl: event.sub_in_player.image_url,
          }
        : null,
    });
  });
  return moments.sort((a, b) => a.at - b.at);
}

export const boardEnd = (moments, extra) => {
  const last = Math.max(extra ? 120 : 90, ...moments.map((m) => m.at));
  // Match the slider's 0.05-minute steps. A max just below 91.2 stops the browser at 91.15.
  return Math.round((last + 0.6) * 20) / 20;
};

/** A side's eleven at a minute: the starters' places, each held by whoever took it; a sent-off player leaves his. */
export function elevenAt(lineup, moments, side, at) {
  const known = new Map(
    [
      ...(lineup?.starters || []),
      ...(lineup?.entered || []),
      ...(lineup?.bench || []),
    ].map((p) => [p.id, p]),
  );
  const places = (lineup?.starters || [])
    .filter((p) => p.x != null)
    .map((p, i) => ({ slot: `${side}-${i}`, x: p.x, y: p.y, player: p }));
  const cards = new Map(),
    goals = new Map();
  for (const moment of moments) {
    if (moment.at > at) break;
    if (moment.kind === "goal" && !moment.ownGoal)
      goals.set(moment.playerId, (goals.get(moment.playerId) || 0) + 1);
    if (moment.side !== side) continue;
    const place = places.find((p) => p.player?.id === moment.playerId);
    if (moment.kind === "change" && place && moment.cameOn)
      Object.assign(place, {
        player: known.get(moment.cameOn.id) || moment.cameOn,
        since: moment.at,
      });
    if (moment.kind === "card") {
      cards.set(moment.playerId, moment.card);
      if (moment.card === "red" && place) place.player = null;
    }
  }
  return places
    .filter((place) => place.player)
    .map((place) => ({
      ...place,
      card: cards.get(place.player.id),
      goals: goals.get(place.player.id) || 0,
    }));
}

/** The provider's place (0 to 1, his own goal at 0) in metres, each team in its own half. */
export const onHalf = ({ x, y }, side) => {
  const depth = 5.5 + ((x - 0.1) / 0.77) * 41;
  return side === "home"
    ? { x: depth, y: y * 68 }
    : { x: 105 - depth, y: 68 - y * 68 };
};
/** A shot's place, taken towards the right, in metres on a pitch where the away side attacks to the left. */
export const onBoard = ({ x, y }, side) =>
  side === "home" ? { x, y: 68 - y } : { x: 105 - x, y };

/** Each side's figures from the shots so far. `team`: the match's own xG, once it is over. */
export function boardTotals(moments, at, coverage = {}, team = null) {
  const empty = () => ({ shots: 0, framed: 0, xg: 0, box: 0, cards: 0 });
  const totals = { home: empty(), away: empty() };
  for (const moment of moments) {
    if (moment.at > at) break;
    const side = totals[moment.side];
    if (moment.kind === "card") side.cards++;
    if ((moment.kind !== "shot" && moment.kind !== "goal") || moment.ownGoal)
      continue;
    side.xg += moment.xg || 0;
    // The match's own count leaves out an attempt that the source gives to nobody.
    if (!moment.playerId) continue;
    side.shots++;
    // Missing detail only affects that team, from that minute on.
    if (moment.framed == null) side.framed = null;
    else if (moment.framed && side.framed != null) side.framed++;
    const inside =
      moment.insideBox ??
      (moment.from &&
        moment.from.x >= 88.5 &&
        Math.abs(moment.from.y - 34) <= 20.16);
    if (inside == null) side.box = null;
    else if (inside && side.box != null) side.box++;
  }
  for (const [name, side] of Object.entries(totals)) {
    if (coverage.shots === false) side.shots = side.framed = side.box = null;
    if (coverage.xg === false) side.xg = null;
    if (coverage.cards === false) side.cards = null;
    if (team) side.xg = team[name];
  }
  return totals;
}

/**
 * The xG the board ends on (docs/FAILURE_MODES_MATCH_XG.md, XG-9). `team`: the match's own, as every other tab gives it.
 * `sum`: what its shots add up to, when that is another figure.
 */
export function boardXg(match, moments, coverage) {
  const team = teamXg(match);
  const { home, away } = boardTotals(moments, Infinity, coverage);
  const sum = { home: home.xg, away: away.xg };
  const two = team && coverage.xg !== false && xgApart(team, sum);
  return { team, sum: two ? sum : null };
}

/** A goal in added time must not show the new win probability until the same score is on the pitch. */
export function boardChances(points, moments) {
  if (!points?.length) return null;
  const goals = new Map(
    moments
      .filter((m) => m.kind === "goal" && m.score)
      .map((m) => [m.score, m.at]),
  );
  return points.map((point) => {
    const at = goals.get(
      Array.isArray(point.score) ? point.score.join("–") : null,
    );
    return at > point.minute ? { ...point, minute: at } : point;
  });
}

/** The probability of each result at a minute, and the points of its curve with a step at each goal. */
export const chancesAt = (points, at) =>
  (points || []).filter((p) => p.minute <= at).at(-1) || null;
export function chanceSteps(points) {
  return (points || []).flatMap((point, i) => {
    const before = points[i - 1];
    return before && String(before.score) !== String(point.score)
      ? [{ ...before, minute: point.minute }, point]
      : [point];
  });
}

const COLUMNS = 48,
  ROWS = 32;
/** The touches of a 16 by 12 grid as a smooth surface from 0 to 1, [column][row] from his own goal line. */
export function touchSurface({ cells, grid }) {
  const spots = cells.map(([column, row, count]) => [
    (column + 0.5) * grid.cell_length_m,
    (row + 0.5) * grid.cell_width_m,
    count,
  ]);
  const surface = Array.from({ length: COLUMNS + 1 }, (_, i) =>
    Array.from({ length: ROWS + 1 }, (_, j) => {
      const x = (i / COLUMNS) * 105,
        y = (j / ROWS) * 68;
      return spots.reduce(
        (sum, [a, b, count]) =>
          sum + count * Math.exp(-((x - a) ** 2 + (y - b) ** 2) / 42),
        0,
      );
    }),
  );
  const top = Math.max(...surface.flat(), 1e-6);
  return surface.map((column) => column.map((value) => value / top));
}
