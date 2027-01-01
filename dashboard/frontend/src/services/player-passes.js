/**
 * Every pass of a player's season (/api/players/{id}/passes, Pro), for the Passing view of his Scouting tab: where each
 * started and ended, in metres on a pitch seen from above with his attack to the right, and what it was.
 */
import { useSeasonRead } from "./season-read.js";

export const useSeasonPasses = (season, id) =>
  useSeasonRead("players", "passes", season, id);

// The marks of the read (backend/api/src/routes/profiles.mjs, PASS_MARKS).
const MARKS = {
  done: 1,
  key: 2,
  assist: 4,
  cross: 8,
  through: 16,
  long: 32,
  switched: 64,
  dead: 128,
  thrown: 256,
};
const metres = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);
// Metres converted from the provider grid, or averaged over a route,
// can fall just below an inclusive threshold through floating-point error.
const reaches = (distance, minimum) => distance >= minimum - 1e-9;
const toGoal = (spot) => metres(spot, { x: 105, y: 34 });
const inArea = ({ x, y }) => x >= 88.5 && Math.abs(y - 34) <= 20.16;

/** How much closer to the goal a pass has to bring the ball to count as progressive: Wyscout's three distances. */
const gainAsked = (from, to) =>
  from.x < 52.5 && to.x < 52.5 ? 30 : from.x >= 52.5 && to.x >= 52.5 ? 10 : 15;

function passOf([minute, x, y, ex, ey, marks], matchId, id) {
  const from = { x: 1.05 * x, y: 68 - 0.68 * y },
    to = { x: 1.05 * ex, y: 68 - 0.68 * ey };
  const pass = { id, matchId, minute, from, to, length: metres(from, to) };
  for (const [name, bit] of Object.entries(MARKS))
    pass[name] = Boolean(marks & bit);
  const played = !pass.dead && !pass.thrown;
  pass.progressive =
    played && reaches(toGoal(from) - toGoal(to), gainAsked(from, to));
  pass.third = played && from.x < 70 && to.x >= 70;
  pass.area = played && !inArea(from) && inArea(to);
  return pass;
}

/** The passes of the read, match by match: a Map from the match's id to its passes, in the order played. */
export function passesByMatch(value) {
  const games = new Map();
  for (const { id, passes } of value?.matches || []) {
    if (!id || !Array.isArray(passes)) continue;
    const located = passes.filter(
      (row) =>
        Array.isArray(row) &&
        row.length >= 6 &&
        row.slice(1, 5).every((n) => Number.isFinite(n) && n >= 0 && n <= 100),
    );
    if (located.length)
      games.set(
        id,
        located.map((row, i) => passOf(row, id, `${id}:${i}`)),
      );
  }
  return games;
}

// As everywhere on the site, a cross and a throw-in are not counted among the passes: a cross has its own line.
const counted = (p) => !p.cross && !p.thrown;
export const PASS_FILTERS = {
  all: counted,
  progressive: (p) => p.progressive,
  third: (p) => p.third,
  area: (p) => p.area,
  key: (p) => p.key,
  long: (p) => counted(p) && p.long,
  through: (p) => counted(p) && p.through,
  switched: (p) => counted(p) && p.switched,
  cross: (p) => p.cross,
  own: (p) => counted(p) && p.from.x < 35,
  middle: (p) => counted(p) && p.from.x >= 35 && p.from.x < 70,
  last: (p) => counted(p) && p.from.x >= 70,
  dead: (p) => counted(p) && p.dead,
};
export const PASS_GROUPS = [
  ["all"],
  ["progressive", "third", "area", "key"],
  ["long", "through", "switched", "cross"],
  ["own", "middle", "last"],
  ["dead"],
];

export function passTotals(passes) {
  const done = passes.filter((p) => p.done).length;
  return {
    passes: passes.length,
    done,
    share: passes.length ? done / passes.length : null,
    assists: passes.filter((p) => p.assist).length,
  };
}

export const SECTORS = 16;
/** The passes by direction, the first sector straight ahead, then clockwise (his right). */
export function passRose(passes) {
  const sectors = Array.from({ length: SECTORS }, () => ({
    passes: 0,
    done: 0,
  }));
  for (const { from, to, done } of passes) {
    const turn = Math.atan2(to.y - from.y, to.x - from.x) / (2 * Math.PI);
    const sector = sectors[(Math.round(turn * SECTORS) + SECTORS) % SECTORS];
    sector.passes++;
    if (done) sector.done++;
  }
  return sectors;
}

export const COLUMNS = 6,
  LANES = 5;
const cellOf = ({ x, y }, columns, lanes) => [
  Math.max(0, Math.min(columns - 1, Math.floor((x / 105) * columns))),
  Math.max(0, Math.min(lanes - 1, Math.floor((y / 68) * lanes))),
];
/** The share of the passes that start (`from`) or end (`to`) in each zone, lane after lane. */
export function passZones(passes, end) {
  const zones = new Array(COLUMNS * LANES).fill(0);
  for (const pass of passes) {
    const [column, lane] = cellOf(pass[end], COLUMNS, LANES);
    zones[lane * COLUMNS + column]++;
  }
  return zones.map((count) => (passes.length ? count / passes.length : 0));
}

/** His main routes: the passes from one zone to another taken together, drawn between their mean places. */
export function passRoutes(passes, most = 14) {
  const routes = new Map();
  for (const pass of passes) {
    const key = `${cellOf(pass.from, 7, 5)}>${cellOf(pass.to, 7, 5)}`;
    const route = routes.get(key) || {
      id: key,
      passes: 0,
      done: 0,
      sum: [0, 0, 0, 0],
    };
    route.passes++;
    if (pass.done) route.done++;
    [pass.from.x, pass.from.y, pass.to.x, pass.to.y].forEach((v, i) => {
      route.sum[i] += v;
    });
    routes.set(key, route);
  }
  return [...routes.values()]
    .map(({ sum, ...route }) => {
      const [x, y, ex, ey] = sum.map((v) => v / route.passes);
      return { ...route, from: { x, y }, to: { x: ex, y: ey } };
    })
    .filter((r) => r.passes >= 3 && reaches(metres(r.from, r.to), 6))
    .sort((a, b) => b.passes - a.passes)
    .slice(0, most);
}

/** The pass nearest to a place of the pitch, within `reach` metres: its line, its end counting a little more. */
export function passNear(passes, spot, reach = 3) {
  let best = null,
    least = reach;
  for (const pass of passes) {
    const dx = pass.to.x - pass.from.x,
      dy = pass.to.y - pass.from.y;
    const along = Math.max(
      0,
      Math.min(
        1,
        ((spot.x - pass.from.x) * dx + (spot.y - pass.from.y) * dy) /
          (dx * dx + dy * dy || 1),
      ),
    );
    const away =
      metres(spot, {
        x: pass.from.x + along * dx,
        y: pass.from.y + along * dy,
      }) +
      0.6 * (1 - along);
    if (away < least) {
      least = away;
      best = pass;
    }
  }
  return best;
}
