/**
 * The tables of the finished seasons that are played in groups and have no official table, worked out from their matches
 * (docs/audits/2026-12-28/FAILURE_MODES_GROUP_TABLES.md). A season whose calendar misses one match of a phase gives nothing.
 */
import { byMeetings, clubsOf, ranked, roundRobin, settled } from "./split-tables.mjs";
import { tunisianFormat, tunisianTables } from "./tunisian-tables.mjs";

const TITLE = "Championship Round", EUROPE = "Europe Play-offs", DOWN = "Relegation Round";
const half = { up: (n) => Math.ceil(n / 2), down: (n) => Math.floor(n / 2) };

// Between clubs level on points: more wins, or the matches between them. The goal difference comes after, and is the rule without either.
const byWins = (a, b) => b.wins - a.wins;
function byMeetingsThenAwayGoals(a, b, rows, matches) {
  const awayGoals = (club) => matches.reduce((goals, m) =>
    goals + (m.away.id === club.id && rows.get(m.home.id)?.points === club.points ? m.away.score : 0), 0);
  return byMeetings(a, b, rows, matches) || awayGoals(b) - awayGoals(a);
}
// Bosnia uses overall difference for ordinary league places. The head-to-head
// table decides a title, European qualification or survival, not a mid-table tie.
function bosnianTie(a, b, rows, matches) {
  const above = [...rows.values()].filter(r => r.points > a.points).length;
  const through = rows.size - [...rows.values()].filter(r => r.points < a.points).length;
  return above >= 4 && through <= rows.size - 2 ? 0 : byMeetings(a, b, rows, matches);
}
const byPlace = "place"; // in a group: the place after the first phase

// BFU art. 4. Away goals separate a pair, not a mini-league of three or more.
// In a single-leg group the head-to-head comparison stops at the regular
// season, even though all results contribute to the final points.
// https://bfunion.bg/uploads/2022-09-01/Naredba_Parvenstva_Turniri-2022.pdf#page=12
// https://bfunion.bg/uploads/2024-08-15/final-naredba-15082024.pdf#page=13
function byDirectGamesAndPairAwayGoals(a, b, rows, matches) {
  const pair = [...rows.values()].filter((r) => r.points === a.points).length === 2;
  return (pair ? byMeetingsThenAwayGoals : byMeetings)(a, b, rows, matches);
}
const bulgarianGroup = (name, size) => ({ name, size, legs: size === 4 ? 2 : 1, regularTie: size !== 4 });
const bulgarian = (title, down) => ({
  meetings: 2, tie: byDirectGamesAndPairAwayGoals,
  groups: [bulgarianGroup(TITLE, title), bulgarianGroup(EUROPE, 4), bulgarianGroup(DOWN, down)],
});

// A single stage can still have three or four meetings per pair. Require
// the whole format for the size of the field, never an arbitrary prefix.
const single = (legs, tie) => [{ legs, tie }];
// PFL art. 8.2, from 2024/25. Earlier editions ranked the direct games first.
const azeriWins = (a, b, rows, matches) =>
  byWins(a, b) || b.difference - a.difference || b.goalsFor - a.goalsFor || byMeetings(a, b, rows, matches);
const two = (meetings, first, second, legs, rules, group) => [{ meetings, ...rules, groups: [
  { size: first, name: TITLE, legs: legs[0], ...group },
  { size: second, name: DOWN, legs: legs[1], ...group },
] }];

/**
 * By league, its formats, the latest first. `meetings`: how often every pair meets before the groups, which follow the places.
 * `half`: the points of the first phase are halved, rounded that way; `own`: the table counts the matches of the group alone, on
 * top of those points; a group without a name plays ties and has no table. `tie`, `groupTie`: between clubs level on points.
 */
export const GROUP_LEAGUES = Object.freeze({
  l_v0000345: single(() => 2), // Women's Super League
  l_v0000294: [ // Gibraltar: from 2023/24 only the top six play on.
    { since: 2023, exact: true, meetings: 2, tie: byMeetings, groups: [{ size: 6, name: TITLE, legs: 1 }] },
    ...two(1, 6, 5, [2, 2], { until: 2022, exact: true, tie: byMeetings }),
  ],
  l_1TTHxD: [ // Iceland added championship and relegation groups in 2022.
    { until: 2021, legs: () => 2 },
    ...two(2, 6, 6, [1, 1], { since: 2022, exact: true }),
  ],
  l_v0000259: single(() => 2), // Sweden
  l_v0000303: single(() => 2), // Kazakhstan
  l_v0000312: single(() => 3, byWins), // Hungary
  l_v0000304: single(() => 4, byMeetings), // Kosovo
  l_v0000265: single(n => n === 12 ? 3 : 4, azeriWins), // Azerbaijan
  l_v0000267: single(n => n === 10 ? 4 : 3, bosnianTie), // Bosnia and Herzegovina
  l_v0000308: single(n => n === 10 ? 4 : 3, byMeetings), // North Macedonia
  l_1LMdEO: two(3, 6, 6, [1, 1]), // Scotland
  l_49Zmno: two(2, 6, 6, [2, 2]), // Denmark
  l_3zsMpo: two(2, 6, 6, [2, 2], { tie: byMeetingsThenAwayGoals }, { half: "down" }), // Austria
  l_4d6Bwl: [...two(3, 6, 6, [1, 1]), { meetings: 4, groups: [] }], // Switzerland, ten clubs and no group before 2023/24
  l_16Sq13: two(2, 6, 8, [2, 1]), // Israel
  l_2xBPKk: two(2, 8, 8, [1, 1], { tie: byMeetings, groupTie: byPlace }), // Serbia
  l_4MU9Yh: two(2, 6, 6, [2, 2], { tie: byMeetings }), // Slovakia
  l_3Ci5Cg: two(2, 6, 6, [(year) => year >= 2025 ? 2 : 1, 1]), // Finland expanded its title group in 2025
  l_0kSJLz: two(2, 6, 10, [2, 1], { tie: byMeetings, groupTie: byPlace }, { half: "up", own: true }), // Romania
  l_0F4I4F: [{ meetings: 2, tie: byMeetings, groupTie: byPlace, groups: [{ size: 6, name: TITLE, legs: 1 }, { size: 4 }, { size: 6, name: DOWN, legs: 1 }] }], // Czechia
  l_2L6d1F: [ // Belgium
    { meetings: 2, tie: byWins, groupTie: byPlace, groups: [{ size: 6, name: TITLE, half: "up", own: true }, { size: 6, name: EUROPE, half: "up", own: true }, { size: 4, name: DOWN }] },
    { meetings: 2, tie: byWins, groupTie: byPlace, groups: [{ size: 4, name: TITLE, half: "up", own: true }, { size: 4, name: EUROPE, half: "up", own: true }] },
  ],
  l_3xwVF2: [ // Greece: the older split has six playing for the title and eight avoiding relegation.
    { meetings: 2, tie: byMeetings, groups: [{ size: 4, name: TITLE }, { size: 4, name: EUROPE, half: "up" }, { size: 6, name: DOWN }] },
    ...two(2, 6, 8, [2, 1], { tie: byMeetings }),
  ],
  l_v0000270: [bulgarian(4, 8), bulgarian(6, 6), bulgarian(6, 4)], // Bulgaria
  l_1dmt9H: [{ meetings: 2, groups: [{ size: 6, name: TITLE }, { size: 6, name: "Group 2" }, { size: 4, name: DOWN }] }], // Ecuador
  l_1xXulJ: [{ tournaments: ["apertura", "clausura"] }], // Colombia
});

/** The clubs that `seed` meets first in `matches`, `size` with itself: its group. */
function groupOf(seed, size, matches) {
  const ids = new Set([seed]);
  for (const m of matches) {
    if (ids.size === size) break;
    if (m.home.id === seed) ids.add(m.away.id);
    else if (m.away.id === seed) ids.add(m.home.id);
  }
  return ids;
}

/** One championship: a first phase, then its groups. `taken`: {club: [points taken in the first phase, after it]}. */
function championship({ meetings, groups, tie, groupTie = tie }, matches, taken, year) {
  const first = roundRobin(matches, meetings);
  if (!first) return null;
  const clubs = clubsOf(first), before = new Set(first), rest = matches.filter((m) => !before.has(m));
  const whole = ranked(first, clubs, 1, (row) => -(taken[row.id]?.[0] ?? 0), tie);
  if (!groups.length) return !rest.length && whole.length === 10 ? [{ name: "", rows: whole }] : null;
  if (groups.reduce((n, group) => n + group.size, 0) > whole.length) return null;
  let counted = first.length;
  const at = new Map(whole.map((row) => [row.id, row])), alone = new Map(ranked(first, clubs).map((row) => [row.id, row.points]));
  const tables = [], free = new Set(at.keys());
  let from = 0;
  for (const [n, { size, name, half: rounded, own, legs = 2, regularTie }] of groups.entries()) {
    if (name) {
      // The best club still free leads this group, and the last club of all is in the last one. Between level clubs, the calendar says.
      const last = n > 0 && from + size === whole.length;
      const ids = groupOf(last ? whole.at(-1).id : whole.find((row) => free.has(row.id)).id, size, rest);
      if (ids.size !== size || ![...ids].every((id) => free.delete(id))) return null;
      const inside = rest.filter((m) => ids.has(m.home.id) && ids.has(m.away.id));
      const phase = roundRobin(inside, typeof legs === "function" ? legs(year) : legs, size);
      if (!phase) return null;
      // When the feed omits round labels, an isolated game after the last
      // weekend may be a European decider between two members of this group.
      // Count it only with evidence from another game of that last round.
      const lastGame = phase.at(-1), previous = phase.at(-2);
      if (!lastGame.round && previous && Date.parse(lastGame.day) - Date.parse(previous.day) > 2 * 86400000 &&
          rest.some((m) => m.day >= lastGame.day && !phase.includes(m) && (ids.has(m.home.id) || ids.has(m.away.id)))) return null;
      counted += phase.length;
      const kept = (id) => (rounded ? half[rounded](at.get(id).points) : at.get(id).points);
      // The half point that the rounding took, or gave, comes first between level clubs.
      const lost = (row) => (rounded ? at.get(row.id).points / 2 - kept(row.id) : 0);
      const level = (a, b, rows, of) => {
        const rounding = lost(b) - lost(a);
        if (rounding) return rounding;
        if (groupTie === byPlace) return at.get(a.id).position - at.get(b.id).position;
        // A club already separated by half a point is outside the direct comparison.
        const peers = rounded ? new Map([...rows].filter(([, row]) => lost(row) === lost(a))) : rows;
        return groupTie?.(a, b, peers, regularTie ? first : of) ?? 0;
      };
      const more = (row) => kept(row.id) - (own ? 0 : alone.get(row.id)) - (taken[row.id]?.[1] ?? 0);
      const among = new Map([...ids].map((id) => [id, clubs.get(id)]));
      tables.push({ name, rows: ranked(own ? phase : [...first, ...phase], among, from + 1, more, level), stage: "playoffs", ...(rounded && { halved: true }) });
    }
    from += size;
  }
  return [...tables.map((table) => ({ ...table, matchesCounted: counted })),
    { name: "", rows: whole, stage: "regular", matchesCounted: first.length }];
}

// Bulgaria has had two different splits with sixteen clubs. Prove that the
// groups partition exactly the corresponding places in the regular table.
// The only allowed unlabelled extra is a later European qualification match.
function completeBulgarian(tables, matches, ids) {
  const [title, europe, down, regular] = tables;
  const clubs = regular.rows.map((r) => r.id);
  if (ids && (ids.size !== clubs.length || clubs.some((id) => !ids.has(id)))) return false;
  const groups = [title, europe, down];
  if (groups.flatMap((g) => g.rows).length !== clubs.length) return false;
  for (const group of groups) {
    const members = new Set(group.rows.map((r) => r.id));
    if (group.rows.some((r) => !members.has(clubs[r.position - 1]))) return false;
  }
  const n = title.matchesCounted;
  if (matches.length === n) return true;
  const final = matches[n], winner = europe.rows[0].id;
  return matches.length === n + 1 && final.day > matches[n - 1].day &&
    title.rows.some((r) => (r.id === final.home.id && winner === final.away.id) ||
      (r.id === final.away.id && winner === final.home.id));
}

/** Two championships a year: every club plays as many matches, then two groups of four from zero, then a final in two legs. */
function tournaments(stages, matches) {
  const clubs = clubsOf(matches), found = [];
  let rest = matches;
  for (const stage of stages) {
    const played = new Map();
    let end = null;
    for (let i = 0; i < rest.length && !end; i += 1) {
      for (const id of [rest[i].home.id, rest[i].away.id]) played.set(id, (played.get(id) ?? 0) + 1);
      const counts = new Set(played.values());
      if (played.size < clubs.size || counts.size > 1 || [...counts][0] < clubs.size - 1) continue;
      const next = rest.slice(i + 1, i + 25), eight = clubsOf(next), whole = ranked(rest.slice(0, i + 1), clubs);
      const lead = whole.find((row) => eight.has(row.id)), one = groupOf(lead?.id, 4, next), other = new Set([...eight.keys()].filter((id) => !one.has(id)));
      if (other.size === 4 && [one, other].every((ids) => roundRobin(next.filter((m) => ids.has(m.home.id) && ids.has(m.away.id)), 2, 4))) end = { i, next, whole, groups: [one, other] };
    }
    if (!end) return null;
    // Between clubs level in a group, the one that leads it by its place in the first phase, then the goal difference.
    const leads = end.groups.map((ids) => end.whole.find((row) => ids.has(row.id)).id), better = (a, b) => leads.includes(b.id) - leads.includes(a.id);
    const groups = end.groups.map((ids, n) => ({ name: `Group ${"AB"[n]}`, rows: ranked(end.next.filter((m) => ids.has(m.home.id)), new Map([...ids].map((id) => [id, clubs.get(id)])), 1, undefined, better), stage }));
    const [leg, reverse] = rest.slice(end.i + 25, end.i + 27);
    const finalists = new Set(groups.map((group) => group.rows[0].id));
    if (!leg || !reverse || leg.home.id === leg.away.id || !finalists.has(leg.home.id) || !finalists.has(leg.away.id)
        || reverse.home.id !== leg.away.id || reverse.away.id !== leg.home.id) return null;
    found.unshift(...groups, { name: "Regular Season", rows: end.whole, stage });
    rest = rest.slice(end.i + 25 + 2);
  }
  return rest.length ? null : found;
}

// The group stages of the European cups before the league phase of 2024/25: a club of each group, from A to H (UEFA). Nothing in the matches says the letter.
const LETTERS = {
  "l_0bfbkO|2021": "t_0UCNPX t_0BrMnM t_3t08JG t_4NZcri t_1cpjqO t_2I313i t_0tnX1I t_4ZwKDn",
  "l_0bfbkO|2022": "t_2toJRF t_0dVrhE t_1cpjqO t_4A7FfD t_4R934X t_4NZcri t_0UCNPX t_4ZwKDn",
  "l_0bfbkO|2023": "t_1cpjqO t_1gkhxH t_4NZcri t_1hKtUw t_3NIiXl t_386iz1 t_0UCNPX t_32jSEF",
  "l_38d9HA|2021": "t_0xMlRV t_13gLEF t_2CaEha t_0acTGj t_15TWxO t_4W9DaV t_2lHR8t t_4LT5Yy",
  "l_38d9HA|2022": "t_1gkhxH t_2wJJY2 t_0HSzvM t_3pK6v1 t_1hKtUw t_4KvHFN t_40kQKX t_0Ep5Xd",
  "l_38d9HA|2023": "t_4LT5Yy t_3eV7Ev t_0TPUj3 t_0r0zEG t_3t6spd t_4SV4jg t_41GCDg t_2lHR8t",
  "l_2WZ2tt|2021": "t_1ta56l t_3CeUfH t_0RhqmW t_1cDwJb t_4KvHFN t_4eCFHQ t_3Ng6PH t_0nmcie",
  "l_2WZ2tt|2022": "t_0vXWmF t_4LT5Yy t_4SV4jg t_0QUJ2Y t_1cDwJb t_3EsmDL t_1DefZW t_2yHOns",
  "l_2WZ2tt|2023": "t_0tnX1I t_2saIo8 t_1G8RuA t_1mTmMO t_4RqKpo t_3QzSiW t_2LBMDR t_2wJJY2",
};
// Points taken from a club, during the first phase and after it: the published tables say so, no match does.
const TAKEN = {
  // The bulletins distinguish regular-season sanctions from those after the split.
  "l_v0000267|2021": { t_v0000324: [3,0] }, // Velež, https://www.rsssf.org/tablesb/bih2022.html
  "l_v0000303|2021": { t_v0003810: [3,0] }, // Jetisu, https://www.rsssf.org/tablesk/kaz2021.html
  "l_0kSJLz|2021": { t_v0015236: [22,42], t_v0018716: [0,26] }, // Gaz Metan, Academica, https://www.rsssf.org/tablesr/roem2022.html
  "l_0kSJLz|2022": { t_365rsF: [9,0] }, // Hermannstadt, https://www.rsssf.org/tablesr/roem2023.html
  "l_2xBPKk|2022": { t_v0018762: [0,9] }, // Kolubara, https://www.rsssf.org/tabless/serv2023.html
  // Published decisions. The matches (including awarded results) still count.
  // https://www.gibraltarfa.com/news/manchester-62-fc-deducted-a-further-6-points-by-club-licensing-units-fib-830
  "l_v0000294|2025": { t_v0015306: [12,0] }, // Manchester 62 FC
  "l_v0000267|2023": { t_v0000291: [3,0] }, // FK Sarajevo
  "l_v0000267|2024": { t_v0018196: [3,0] }, // Sloboda Tuzla
  "l_16Sq13|2022": { t_3EwBw0: [0,3], t_3A3W9Z: [0,3], t_2W4Cwa: [0,3], t_2YA08x: [0,1] }, // Maccabi Haifa FC, Hapoel Be'er Sheva FC, Beitar Jerusalem FC, Hapoel Tel Aviv FC
  "l_16Sq13|2023": { t_3EwBw0: [2,0], t_1IswJk: [1,0], t_2W4Cwa: [5,0], t_2YA08x: [1,0] }, // Maccabi Haifa FC, Ihoud Bnei Sakhnin FC, Beitar Jerusalem FC, Hapoel Tel Aviv FC
  "l_16Sq13|2024": { t_3A3W9Z: [2,0], t_3EwBw0: [1,0], t_1IswJk: [1,0], t_2W4Cwa: [0,1] }, // Hapoel Be'er Sheva FC, Maccabi Haifa FC, Ihoud Bnei Sakhnin FC, Beitar Jerusalem FC
  "l_16Sq13|2025": { t_2YA08x: [2,0], t_3BIVFa: [8,0] }, // Hapoel Tel Aviv FC, Ironi Tiberias FC
  "l_1dmt9H|2025": { t_4XAyqI: [0,9] }, // CD El Nacional
  "l_2xBPKk|2024": { t_2qtUBs: [0,6] }, // FK Tekstilac Odžaci
  "l_3zsMpo|2022": { t_1AVPg7: [3,0] }, // FK Austria Wien
};

function formatsFor(league, year) {
  return (GROUP_LEAGUES[league] ?? []).filter(f => year >= (f.since ?? 0) && year <= (f.until ?? Infinity));
}

// Only these domestic formats require the entire registered field in the table.
export const checksRoster = league => GROUP_LEAGUES[league]?.some(f => f.legs || f.exact);

// Some calendars never mark a season as current. Keep the existing standings
// only if the scheduled legs are all present and every result agrees with them.
// A postponed game alone cannot keep a closed season open.
export function ongoingCalendar(league, season, matches, rows) {
  const year = Number(String(season).slice(0, 4)), today = new Date().toISOString().slice(0,10);
  const [format] = formatsFor(league, year);
  if (!format?.legs && !format?.exact) return false;
  const clubs = clubsOf(matches), legs = format.legs?.(clubs.size) ?? format.meetings;
  // A four-leg league can publish its second home-and-away cycle only after
  // the winter break. Keep the table provisional until the season expires.
  const winter = legs === 4 && today < (year+1)+"-07-01" &&
    matches.every(m => settled(m) && m.day >= year+"-07-01" && m.day <= today);
  if (clubs.size !== rows.length || (!winter && !matches.some(m => m.status === "not_started")) ||
      matches.some(m => m.playoff || Number(m.day.slice(0,4)) > year+1 ||
        !(settled(m) || m.status === "postponed" || (m.status === "not_started" && m.day >= today))) ||
      roundRobin(matches, winter ? 2 : legs, clubs.size)?.length !== matches.length) return false;
  const byId = new Map(rows.map(r => [r.id, r]));
  return ranked(matches, clubs).every(r => ["played","wins","draws","losses","goalsFor","goalsAgainst","points"]
    .every(field => r[field] === byId.get(r.id)?.[field]));
}

// There are no additional play-offs outside these groups. Every team must
// have reached the right group, and no score may go unused.
function exactGroups(tables, played, ids, format) {
  const regular = tables.at(-1).rows, groups = tables.slice(0,-1);
  if (ids?.size !== regular.length || regular.some(r => !ids.has(r.id)) ||
      (format.groups.length > 1 && groups.flatMap(t => t.rows).length !== regular.length)) return false;
  return groups.every(t => {
    const members = new Set(t.rows.map(r => r.id));
    return t.matchesCounted === played.length && t.rows.every(r => members.has(regular[r.position-1]?.id));
  });
}

/** Whether the seasons of `league` are played in groups, the season of label `season` for a European cup. */
export const playedInGroups = (league, season) => league in GROUP_LEAGUES || !!tunisianFormat(league, season) || `${league}|${String(season).slice(0, 4)}` in LETTERS;

/**
 * The tables of a finished season of `league`, the groups first; null when its matches do not follow a format it had. `season`: its
 * label; `ids`: the clubs of its table, which tell a group stage from the ties around it.
 */
export function groupTables(league, season, matches, ids) {
  const played = matches.filter(settled).sort((a, b) => a.day.localeCompare(b.day) || String(a.id).localeCompare(String(b.id))), edition = `${league}|${String(season).slice(0, 4)}`;
  if (!played.length || matches.some((m) => m.status !== "canceled" && !settled(m))) return null;
  const tunisia = tunisianFormat(league, season);
  if (tunisia) return tunisianTables(tunisia, played, ids);
  if (LETTERS[edition]) {
    // All eight groups are played together, six rounds of sixteen games. The
    // knockout rounds that follow may contain exactly the same home/away pairing.
    if (ids?.size !== 32) return null;
    const inside = played.filter((m) => ids.has(m.home.id) && ids.has(m.away.id) && !m.playoff &&
      (!m.round || /^(?:group stage(?:\s*-\s*|\s+))?[1-6]$/i.test(m.round))).slice(0, 96), clubs = clubsOf(inside);
    if (inside.length !== 96 || inside.some((m, n) => n > 0 && Date.parse(m.day) - Date.parse(inside[n-1].day) > 28 * 86400000)) return null;
    const groups = LETTERS[edition].split(" ").map((seed) => groupOf(seed, 4, inside)), phases = groups.map((group) => group.size === 4 && roundRobin(inside.filter((m) => group.has(m.home.id) && group.has(m.away.id)), 2, 4));
    if (phases.some((phase) => phase?.length !== 12) || new Set(groups.flatMap((group) => [...group])).size !== 32) return null;
    return groups.map((group, n) => ({ name: `Group ${"ABCDEFGH"[n]}`, rows: ranked(phases[n], new Map([...group].map((id) => [id, clubs.get(id)])), 1, undefined, byMeetings) }));
  }
  const year = Number(String(season).slice(0, 4));
  for (const format of formatsFor(league, year)) {
    const leagueGames = played.filter((m) => !m.playoff && (!m.round || /^\d+$/.test(m.round)));
    if (format.legs) {
      const clubs = clubsOf(leagueGames);
      if (clubs.size !== ids?.size || [...clubs.keys()].some(id => !ids.has(id))) return null;
      const phase = roundRobin(leagueGames, format.legs(clubs.size), clubs.size);
      if (!phase || phase.length !== played.length) return null;
      const taken = TAKEN[edition];
      const tie = league === "l_v0000265" && Number(String(season).slice(0,4)) < 2024 ? byDirectGamesAndPairAwayGoals : format.tie;
      const rows = ranked(phase, clubs, 1, r => -(taken?.[r.id]?.[0] ?? 0), tie);
      // Both withdrawals retained their results but had no final place.
      // https://www.rsssf.org/tablesn/nmkd2025.html
      const placed = edition === "l_v0000308|2024"
        ? rows.filter(r => r.id !== "t_v0017446" && r.id !== "t_v0017479") : rows;
      return [{ name: "", rows: placed.map((r,i) => ({...r, position:i+1})) }];
    }
    const rules = league === "l_v0000294" && year >= 2025 ? { ...format, groupTie: byPlace } : format;
    const tables = format.tournaments ? tournaments(format.tournaments, played)
      : championship(rules, leagueGames, TAKEN[edition] ?? {}, year);
    if (tables && format.exact && !exactGroups(tables, played, ids, format)) continue;
    if (tables && (league !== "l_v0000270" || completeBulgarian(tables, leagueGames, ids))) return tables;
  }
  return null;
}
