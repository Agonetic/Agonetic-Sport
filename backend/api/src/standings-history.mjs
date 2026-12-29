/** Historical standings that can be vouched for by a known league schedule.
 * A points adjustment is a published fact. Never infer one from missing games.
 */
import { byMeetings, clubsOf, pairOf, ranked, roundRobin, settled } from "./split-tables.mjs";

// Number of meetings per pair in the plain league phase, excluding promotion ties.
const HOME_AWAY = new Set([
  "l_3FJFUl", "l_0275VP", "l_4WFCIZ", "l_4DWyTT", "l_0ahLw8", "l_1W6idJ", "l_1Isor4", "l_3hvsne", "l_47077Y",
  "l_0ErfuF", "l_3kyHLd", "l_0ALvwF", "l_0jy5yE", "l_4QexZg", "l_4H43wr", "l_49KZaB", "l_0S1uaf", "l_1BFfna",
  "l_3wr44B", "l_0Lpz1f", "l_0aEfof", "l_1D8Xrl", "l_0uqFK8", "l_1XsMdH", "l_214sqK", "l_2Mh0jT",
]);
const FOUR_LEGS = new Set(["l_1eJSA7", "l_2tFk9k", "l_4auCPk", "l_v0000324"]);
const FIRST_LEAGUE = "l_1BFfna", MLS = "l_0eg6C9", USL = "l_3yVUAO";

// Turkish federation's sanctions. These facts belong only to the edition in which they were published.
// https://www.tff.org/default.aspx?pageID=1731 and https://www.tff.org/default.aspx?pageID=1772
const DEDUCTED = {
  "l_1BFfna|2024": { t_1B9WHN: 21 },
  "l_1BFfna|2025": { t_2BN91f: 63 },
};

const byWins = (a, b) => b.wins - a.wins || b.difference - a.difference || b.goalsFor - a.goalsFor || a.position - b.position;
const positions = (rows) => rows.map((row, i) => ({ ...row, position: i + 1 }));
const playedFields = ["played", "wins", "draws", "losses"];
const same = (rows, totals, fields) => {
  const byId = new Map(totals.map((r) => [r.id, r]));
  return rows.length === byId.size && new Set(rows.map((r) => r.id)).size === rows.length &&
    rows.every((r) => fields.every((key) => r[key] === byId.get(r.id)?.[key]));
};

/** Within a USL conference every club meets all the others home and away. Between
 * conferences opponents meet at most once. Require the complete partition before
 * using direct points, direct GD and points per conference game (USL Championship,
 * https://www.uslchampionship.com/race-to-the-playoffs). Cross-conference slots
 * in this aggregate have no official seed: keep the wins-first comparison there.
 */
function conferenceOrder(rows, games) {
  const meetings = new Map();
  for (const match of games) {
    const key = pairOf(match);
    const home = meetings.get(key) ?? new Set();
    if (home.has(match.home.id) || match.home.id === match.away.id) return null;
    home.add(match.home.id);
    meetings.set(key, home);
  }
  const first = rows[0], inFirst = (r) => r === first || meetings.get(pairOf({ home: first, away: r }))?.size === 2;
  const conferences = [rows.filter(inFirst), rows.filter((r) => !inFirst(r))];
  const order = [...rows].sort((a, b) => b.points - a.points || byWins(a, b));
  for (const group of conferences) {
    const ids = new Set(group.map((r) => r.id)), internal = [];
    for (const game of games) {
      const home = ids.has(game.home.id), away = ids.has(game.away.id);
      if (home && away) internal.push(game);
      if (home !== away && meetings.get(pairOf(game)).size > 1) return null;
    }
    if (internal.length !== ids.size * (ids.size - 1) || !roundRobin(internal, 2, ids.size)) return null;
    const points = new Map(ranked(internal, clubsOf(internal)).map((r) => [r.id, r.points]));
    for (const value of new Set(group.map((r) => r.points))) {
      const tied = group.filter((r) => r.points === value);
      if (tied.length < 2) continue;
      const peers = new Map(tied.map((r) => [r.id, r]));
      const direct = ranked(internal.filter((m) => peers.has(m.home.id) && peers.has(m.away.id)), peers);
      // The conference schedules have identical denominators, verified above.
      const mini = new Map(direct.map((r) => [r.id, r]));
      tied.sort((a, b) => mini.get(b.id).points - mini.get(a.id).points ||
        mini.get(b.id).difference - mini.get(a.id).difference || points.get(b.id) - points.get(a.id) || byWins(a, b));
      let n = 0;
      for (const [i, r] of order.entries()) if (peers.has(r.id)) order[i] = tied[n++];
    }
  }
  return order;
}

/** Keep the original data and signal an incomplete edition when an exact regular
 * calendar cannot be reconciled, even if every team happens to have the same count. */
export async function historicalTable(league, season, table, fixtures) {
  const { rows } = table;
  const meetings = HOME_AWAY.has(league) ? 2 : FOUR_LEGS.has(league) ? 4 : null;
  if (!meetings && league !== USL && league !== MLS) return table;
  const incomplete = { ...table, incomplete: true };
  if (!rows.length || !rows[0].played || rows.some((r) => r.played !== rows[0].played)) return incomplete;
  if (league === MLS) return { ...table, rows: positions([...rows].sort((a, b) => b.points - a.points || byWins(a, b))) };
  if (meetings && rows[0].played !== meetings * (rows.length - 1)) return incomplete;
  const games = (await fixtures()).filter((m) => settled(m) && !m.playoff)
    .sort((a, b) => a.day.localeCompare(b.day) || String(a.id).localeCompare(String(b.id)));
  const phase = meetings ? roundRobin(games, meetings, rows.length) : games.slice(0, rows[0].played * rows.length / 2);
  if (!phase) return incomplete;
  const clubs = clubsOf(phase);
  if (!same(rows, ranked(phase, clubs), [...playedFields, "goalsFor", "goalsAgainst"])) return incomplete;
  if (league === USL) {
    const ordered = conferenceOrder(rows, phase);
    return ordered ? { ...table, rows: positions(ordered) } : incomplete;
  }
  if (league !== FIRST_LEAGUE) return table;
  const penalties = DEDUCTED[league + "|" + String(season).slice(0, 4)] ?? {};
  const stored = new Map(rows.map((r) => [r.id, r]));
  const adjustment = (r) => r.id in penalties ? -penalties[r.id] : stored.get(r.id).points - r.points;
  const order = ranked(phase, clubs, 1, adjustment, byMeetings);
  return { ...table, rows: order.map(({ id, position, points }) =>
    ({ ...stored.get(id), position, points, ...(penalties[id] && { deducted: penalties[id] }) })) };
}

/** A stored source can repeat the regular table alongside two complementary
 * groups. Compare scored and conceded goals over the full field, never an
 * individual group that also played teams outside it. */
function blocks(tables) {
  const stages = new Map();
  for (const table of tables) {
    const list = stages.get(table.stage) ?? [];
    list.push(table);
    stages.set(table.stage, list);
  }
  return [...stages.values()].flatMap((list) => {
    const teams = new Set(list.flatMap((t) => t.rows.map((r) => r.id)));
    const full = list.filter((t) => t.rows.length === teams.size);
    const other = list.filter((t) => !full.includes(t));
    return [...full.map((t) => [t]), ...(other.length ? [other] : [])];
  });
}

export async function checkedGoals(tables, fixtures) {
  const changes = new Map();
  for (const block of blocks(tables)) {
    const rows = block.flatMap((t) => t.rows);
    const total = (key) => rows.reduce((sum, r) => sum + r[key], 0);
    if (!rows.length || new Set(rows.map((r) => r.id)).size !== rows.length ||
        rows.some((r) => ![...playedFields, "goalsFor", "goalsAgainst"].every((key) => Number.isInteger(r[key]))) ||
        total("wins") !== total("losses") || total("draws") % 2 ||
        (total("goalsFor") === total("goalsAgainst") && rows.every((r) => r.difference === r.goalsFor - r.goalsAgainst))) continue;
    const games = (await fixtures()).filter(settled);
    const totals = ranked(games, clubsOf(games));
    const proven = same(rows, totals, playedFields);
    const byId = new Map(totals.map((r) => [r.id, r]));
    for (const table of block) {
      changes.set(table, proven ? { ...table, goalsSource: "fixtures", rows: table.rows.map((r) => {
        const { goalsFor, goalsAgainst, difference } = byId.get(r.id);
        return { ...r, goalsFor, goalsAgainst, difference };
      }) } : null);
    }
  }
  return tables.map((t) => changes.has(t) ? changes.get(t) : t).filter(Boolean);
}
