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
const SLOVENIA = "l_v0000324";
const FOUR_LEGS = new Set(["l_1eJSA7", "l_2tFk9k", "l_4auCPk", SLOVENIA]);
const FIRST_LEAGUE = "l_1BFfna", MLS = "l_0eg6C9", USL = "l_3yVUAO";
const ARMENIA = "l_v0000260", SEGUNDA = "l_3kyHLd";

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

// FFA professional regulations, art. 15.02 (2022/23) and 13.02 (from 2023/24).
// RFEF, Segunda División, art. 17. Goals scored in the mini-league are not
// a Spanish criterion. For two clubs compare the aggregate score directly.
// https://rfef.es/sites/default/files/2026-06/1._CNL_Primera_y_Segunda_Division.pdf#page=10
// NZS competition regulations, art. 50. Only apply final tiebreakers to
// verified final results. Awarded scores count, cancelled matches do not.
function directOrder(league, year, rows, matches) {
  const awayGoals = (games, id) => games.reduce((n, m) => n + (m.away.id === id && settled(m) ? m.away.score : 0), 0);
  const direct = new Map();
  for (const points of new Set(rows.map((r) => r.points))) {
    const peers = new Map(rows.filter((r) => r.points === points).map((r) => [r.id, r]));
    if (peers.size < 2) continue;
    const games = matches.filter((m) => peers.has(m.home.id) && peers.has(m.away.id));
    for (const row of ranked(games, peers)) {
      direct.set(row.id, { ...row, size: peers.size, away: league === SLOVENIA ? awayGoals(games, row.id) : 0 });
    }
  }
  const tie = (a, b) => {
    const x = direct.get(a.id), y = direct.get(b.id);
    if (league === SLOVENIA) return y.points - x.points || y.difference - x.difference || y.away - x.away ||
      b.difference - a.difference || b.goalsFor - a.goalsFor || awayGoals(matches, b.id) - awayGoals(matches, a.id);
    if (league === SEGUNDA) return (x.size > 2 ? y.points - x.points : 0) || y.difference - x.difference ||
      b.difference - a.difference || b.goalsFor - a.goalsFor;
    return y.points - x.points || y.difference - x.difference || y.goalsFor - x.goalsFor ||
      b.wins - a.wins || (year >= 2023 ? b.goalsFor - a.goalsFor : 0) || b.difference - a.difference;
  };
  // Discipline and lots cannot be reconstructed from scores. Preserve the stored order there.
  return positions([...rows].sort((a, b) => b.points - a.points || tie(a, b) || a.position - b.position));
}

// Promotion semifinals can be labelled "1/2" with no playoff flag, or numbered
// after the regular rounds. An odd-sized field needs a bye each matchday.
function segundaRound(round, clubs) {
  const label = String(round ?? "").trim();
  if (/^\d+$/.test(label)) return Number(label) <= 2 * (clubs - 1 + clubs % 2);
  return !/^(?:1\s*\/\s*\d+|(?:semi[ -]?)?final|play[ -]?off)/i.test(label);
}

// A computed table can predate an award. An adjustment is safe only when
// the stored aggregate agrees in every field with exactly the played games.
// Keep the original metadata and never remove sanctions or guess a score.
function decidedTable(league, table, games, meetings) {
  const { rows } = table;
  const clubs = clubsOf(games);
  const fields = [...playedFields, "goalsFor", "goalsAgainst", "points", "difference"];
  const fits = (matches) => same(rows, ranked(matches, clubs), fields);
  if (games.some(m => m.playoff) || !roundRobin(games, meetings, rows.length) ||
      games.length !== meetings * rows.length * (rows.length-1) / 2) return null;
  if (games.every(settled) && games.some(m => m.status === "awarded") &&
      fits(games.filter(m => m.status === "finished"))) {
    const stored = new Map(rows.map(r => [r.id, r]));
    const adjusted = ranked(games, clubs).map(r => ({ ...r, uefaId: stored.get(r.id).uefaId }));
    if (league !== SLOVENIA) return { ...table, rows: adjusted };
    return { ...table, rows: directOrder(league, null, adjusted.map(r => ({ ...r, position: stored.get(r.id).position })), games) };
  }
  // In Slovenia the club which withdrew between the two halves kept its
  // played results. Require every remaining leg of just that club to be
  // cancelled and every other result to agree, including the awards.
  if (league !== SLOVENIA || games.some(m => m.status !== "canceled" && !settled(m))) return null;
  const voids = games.filter(m => m.status === "canceled");
  if (voids.length !== meetings * (rows.length-1) / 2 || !fits(games)) return null;
  const withdrawn = rows.filter(r => voids.every(g => g.home.id === r.id || g.away.id === r.id));
  if (withdrawn.length !== 1) return null;
  const id = withdrawn[0].id;
  const later = Math.min(...voids.map(g => Date.parse(g.day)));
  if (!Number.isFinite(later) || games.some(m => settled(m) && (m.home.id === id || m.away.id === id) &&
      Date.parse(m.day) >= later)) return null;
  if (new Set(voids.map(g => g.home.id + "|" + g.away.id)).size !== voids.length) return null;
  return { ...table, rows: directOrder(league, null, rows.filter(r => r.id !== id), games) };
}

/** Keep the original data and signal an incomplete edition when an exact regular
 * calendar cannot be reconciled, even if every team happens to have the same count. */
export async function historicalTable(league, season, table, fixtures, archiveTeams = null, unknownCurrent = false) {
  const { rows } = table;
  const year = Number(String(season).slice(0, 4));
  // FFA art. 12.01 changed from four meetings to three in 2024/25.
  const meetings = league === ARMENIA ? (year >= 2024 ? 3 : 4) : HOME_AWAY.has(league) ? 2 : FOUR_LEGS.has(league) ? 4 : null;
  if (!meetings && league !== USL && league !== MLS) return table;
  const incomplete = { ...table, incomplete: true };
  if (archiveTeams !== null && league === "l_214sqK") {
    const games = await fixtures();
    if (!games.every(settled) || games.some(m => m.playoff)) return incomplete;
    const phase = roundRobin(games, 2, archiveTeams);
    if (!phase || phase.length !== games.length) return incomplete;
    return { ...table, rows: ranked(phase, clubsOf(phase), 1, undefined, byMeetings) };
  }
  if (!rows.length || !rows[0].played) return incomplete;
  if (rows.some(r => r.played !== rows[0].played) || (meetings && rows[0].played !== meetings * (rows.length - 1))) {
    if (!meetings || league === ARMENIA || league === SEGUNDA || league === FIRST_LEAGUE) return incomplete;
    const matches = await fixtures();
    // Some Opta leagues leave the current-season marker unset. Do not
    // require a finished round-robin before the next scheduled game.
    const today = new Date().toISOString().slice(0, 10);
    if (unknownCurrent && matches.length === meetings * rows.length * (rows.length-1) / 2 &&
        matches.some(m => m.status === "not_started") &&
        matches.every(m => !m.playoff && Number(m.day.slice(0, 4)) <= year+1 &&
          (settled(m) || (m.status === "not_started" && m.day >= today))) &&
        roundRobin(matches, meetings, rows.length) &&
        same(rows, ranked(matches, clubsOf(matches)), [...playedFields, "goalsFor", "goalsAgainst", "points"])) return table;
    return decidedTable(league, table, matches, meetings) ?? incomplete;
  }
  if (league === MLS) return { ...table, rows: positions([...rows].sort((a, b) => b.points - a.points || byWins(a, b))) };
  const strict = league === ARMENIA || league === SEGUNDA;
  const calendar = (await fixtures()).filter((m) => !m.playoff && (league !== SEGUNDA || segundaRound(m.round, rows.length)));
  if (strict && calendar.some((m) => m.status !== "canceled" && !settled(m))) return incomplete;
  const games = calendar.filter(settled)
    .sort((a, b) => a.day.localeCompare(b.day) || String(a.id).localeCompare(String(b.id)));
  const phase = meetings ? roundRobin(games, meetings, rows.length) : games.slice(0, rows[0].played * rows.length / 2);
  if (!phase || (strict && phase.length !== games.length)) return incomplete;
  const clubs = clubsOf(phase);
  const fields = [...playedFields, "goalsFor", "goalsAgainst"];
  if (strict) fields.push("points", "difference");
  if (!same(rows, ranked(phase, clubs), fields)) return incomplete;
  if (strict || league === SLOVENIA) return { ...table, rows: directOrder(league, year, rows, phase) };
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
