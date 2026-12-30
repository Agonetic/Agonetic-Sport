/** Tunisia's closed two-pool period. FTF sports regulations, arts. 22 and 33.
 * https://www.ftf.org.tn/fr/wp-content/uploads/2014/12/REGLEMENTS-GENERAUX-2023_2024.pdf#page=55
 * Bonuses are indexed by qualification place within each pool. The other
 * places are either decided in head-to-head fixtures or relegated directly.
 */
import { clubsOf, pairOf, ranked, roundRobin } from "./split-tables.mjs";

const formats = {
  2021: { size: 8, title: [3, 2, 1], downFrom: 6, down: [1, 0], deciders: 2 },
  2022: { size: 8, title: [4, 3, 2, 1], downFrom: 5, down: [4, 2, 0], deciders: 0 },
  2023: { size: 7, title: [3, 2, 1], downFrom: 4, down: [4, 3, 2, 0], deciders: 1 },
};

export const tunisianFormat = (league, season) => league === "l_v0000332" && formats[String(season).slice(0, 4)];

// A new provider key changes the public id. Old snapshots contain only the original Vega id.
const isClub = (side, id) => side.internalId == null ? side.id === "t_v" + String(id).padStart(7, "0") : side.internalId === id;

const inside = (games, clubs) => games.filter((m) => clubs.has(m.home.id) && clubs.has(m.away.id));
const byId = (games) => new Map(ranked(games, clubsOf(games)).map((row) => [row.id, row]));

// Art. 22: direct points and difference, then difference and goals across
// ALL first legs. Postponements can put a first leg after a return fixture.
function standings(games, first = 1, bonus = new Map()) {
  const legs = new Map();
  for (const game of games) if (!legs.has(pairOf(game))) legs.set(pairOf(game), game);
  const outward = byId([...legs.values()]);
  let unresolved = false;
  function tie(a, b, rows) {
    const level = [...rows.values()].filter((row) => row.points === a.points);
    const direct = byId(inside(games, new Set(level.map((row) => row.id))));
    const compare = (x, y) => direct.get(y).points - direct.get(x).points ||
      direct.get(y).difference - direct.get(x).difference ||
      outward.get(y).difference - outward.get(x).difference || outward.get(y).goalsFor - outward.get(x).goalsFor;
    const order = compare(a.id, b.id);
    if (order) return order;
    // Goals between only the clubs still tied. No fair-play record or draw in this feed.
    const left = new Set(level.filter((row) => !compare(a.id, row.id)).map((row) => row.id));
    const remaining = byId(inside(games, left));
    const goals = remaining.get(b.id).goalsFor - remaining.get(a.id).goalsFor;
    if (!goals) unresolved = true;
    return goals;
  }
  const rows = ranked(games, clubsOf(games), first, (row) => bonus.get(row.id) ?? 0, tie);
  return unresolved ? null : rows;
}

const between = (match, a, b) => pairOf(match) === pairOf({ home: a, away: b });

// A later knockout tie can repeat an exact league pairing. Account for each
// one separately so it cannot stand in for a missing second leg.
function decidersFit(extra, seeds, down, lastDay) {
  if (!extra.length) return true;
  if (extra[0].day <= lastDay) return false;
  if (extra.length === 1) return between(extra[0], down.at(-1), down.at(-2));
  // The two relegation ties following Chebba's reinstatement in 2022.
  const [semi, final] = extra;
  if (!between(semi, down.at(-1), seeds[0].at(-1)) || semi.home.score === semi.away.score) return false;
  const winner = semi.home.score > semi.away.score ? semi.home : semi.away;
  return final.day > semi.day && between(final, winner, down.at(-2));
}

export function tunisianTables(format, matches, ids) {
  const { size, title, downFrom, down, deciders } = format;
  const first = matches.slice(0, 2 * size * (size - 1)), clubs = clubsOf(first);
  if (clubs.size !== size * 2 || ids?.size !== clubs.size || [...clubs.keys()].some((id) => !ids.has(id))) return null;

  // The matches have no group letters. Monastir was in B in each of these
  // three editions only. Verify both whole home-and-away schedules.
  const b = clubsOf(first.filter((m) => isClub(m.home, 13446) || isClub(m.away, 13446)));
  const a = new Set([...clubs.keys()].filter((id) => !b.has(id)));
  const pools = [inside(first, a), inside(first, b)];
  if (b.size !== size || pools.some((games) => games.length !== size * (size - 1) || !roundRobin(games, 2, size))) return null;
  const groups = pools.map((games) => standings(games));
  if (groups.some((rows) => !rows)) return null;

  // TAS 2022/A/8986 awarded CA-Chebba to the visitors after the championship.
  // TAS 2022/A/9032 §63 leaves its final standings intact. Qualifying places
  // used the home victory. Restore only those points for the draw and bonuses.
  const seeds = [...groups];
  const award = format === formats[2021] && pools[1].find((m) =>
    m.day === "2022-04-13" && isClub(m.home, 17245) && isClub(m.away, 16450) &&
    m.status === "awarded" && m.home.score === 0 && m.away.score === 2);
  if (award) {
    seeds[1] = standings(pools[1], 1, new Map([[award.home.id, 3], [award.away.id, -3]]));
    if (!seeds[1]) return null;
  }

  const rest = matches.slice(first.length), unused = new Set(rest), tables = [];
  let lastDay;
  for (const [name, place, points] of [["Championship Round", 1, title], ["Relegation Round", downFrom, down]]) {
    const bonus = new Map(seeds.flatMap((rows) => points.map((value, i) => [rows[place - 1 + i].id, value])));
    const phase = roundRobin(inside(rest, bonus), 2, bonus.size);
    if (!phase) return null;
    const rows = standings(phase, 2 * (place - 1) + 1, bonus);
    if (!rows) return null;
    tables.push({ name, stage: "playoffs", rows });
    for (const match of phase) unused.delete(match);
    lastDay = phase.at(-1).day;
  }
  // The fourth and fifth places played for positions seven to ten in 2021/22.
  for (let i = title.length; i < downFrom - 1; i++) {
    const match = [...unused].find((m) => between(m, seeds[0][i], seeds[1][i]));
    if (!match) return null;
    unused.delete(match);
  }
  if (unused.size !== deciders || !decidersFit([...unused], seeds, tables[1].rows, lastDay)) return null;
  const counted = first.length + tables.reduce((n, table) => n + table.rows.length * (table.rows.length - 1), 0);
  return [...tables.map((table) => ({ ...table, matchesCounted: counted })),
    ...groups.map((rows, i) => ({ name: `Group ${"AB"[i]}`, stage: "regular", rows, matchesCounted: first.length }))];
}
