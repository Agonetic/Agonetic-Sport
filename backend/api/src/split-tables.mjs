/**
 * The tables of the leagues that split and have no usable official source, worked out from their matches
 * (docs/audits/2026-12-24/FAILURE_MODES_LEAGUES_WITHOUT_TABLE.md, D). The calendar tells the phases: every club meets
 * every other `meetings` times, then each plays its own group, all its points kept.
 */
export const SPLIT_LEAGUES = Object.freeze({
  // Cyprus: a double round-robin, then the first six and the others apart.
  l_v0000286: { meetings: 2, stages: ["regular", "playoffs"], groups: ["Championship Round", "Relegation Round"] },
  // Malta: an opening and a closing round, each a single round-robin and then two groups of six. Before 2024/25, a double round-robin.
  l_v0000310: { meetings: 1, halvesFrom: 2024, halves: ["apertura", "clausura"], groups: ["Championship Round", "Relegation Round"] },
  // New Zealand: regional leagues, then the national championship, a single round-robin and its final.
  l_v0000314: { meetings: 1, championship: true },
});

export const pairOf = (m) => (m.home.id < m.away.id ? `${m.home.id}|${m.away.id}` : `${m.away.id}|${m.home.id}`);
export const clubsOf = (matches) => new Map(matches.flatMap((m) => [[m.home.id, m.home], [m.away.id, m.away]]));
export const settled = (m) => (m.status === "finished" || m.status === "awarded") && Number.isInteger(m.home.score) && Number.isInteger(m.away.score);

const byDifference = (a, b) => b.difference - a.difference || b.goalsFor - a.goalsFor;

/** Points, goal difference and goals in the mini-league of all the clubs level on points. */
export function byMeetings(a, b, rows, matches) {
  const level = new Map([...rows].filter(([, row]) => row.points === a.points));
  const mini = ranked(matches.filter((m) => level.has(m.home.id) && level.has(m.away.id)), level);
  const [x, y] = [a, b].map((row) => mini.find((r) => r.id === row.id));
  return y.points - x.points || byDifference(x, y);
}

/** The rows of the clubs of `among` over `matches`, ranked by points, goal difference and goals, from `first`. `more`: points to add to a row. */
export function ranked(matches, among, first = 1, more = () => 0, tie = byDifference) {
  const rows = new Map([...among].map(([id, club]) => [id, { id, name: club.name, imageUrl: club.imageUrl ?? null, uefaId: null, played: 0, wins: 0, draws: 0, losses: 0, goalsFor: 0, goalsAgainst: 0, points: 0 }]));
  for (const m of matches) {
    if (!settled(m)) continue;
    for (const [side, other] of [[m.home, m.away], [m.away, m.home]]) {
      const row = rows.get(side.id);
      if (!row) continue;
      row.played += 1;
      row.goalsFor += side.score;
      row.goalsAgainst += other.score;
      if (side.score > other.score) (row.wins += 1), (row.points += 3);
      else if (side.score === other.score) (row.draws += 1), (row.points += 1);
      else row.losses += 1;
    }
  }
  for (const [id, row] of rows) rows.set(id, { ...row, points: row.points + more(row), difference: row.goalsFor - row.goalsAgainst });
  return [...rows.values()]
    .sort((a, b) => b.points - a.points || tie(a, b, rows, matches) || byDifference(a, b) || a.name.localeCompare(b.name, "en"))
    .map((row, n) => ({ ...row, position: first + n }));
}

/** A phase is a prefix of the calendar. Do not fetch a missing leg from the following phase. */
export function roundRobin(matches, meetings, size = clubsOf(matches).size) {
  const count = (meetings * size * (size - 1)) / 2;
  if (size < 2 || matches.length < count) return null;
  const phase = matches.slice(0, count), visits = new Map(), pairs = new Map();
  for (const m of phase) {
    if (m.home.id === m.away.id) return null;
    const key = pairOf(m), at = m.home.id + "|" + m.away.id;
    pairs.set(key, (pairs.get(key) ?? 0) + 1);
    visits.set(at, (visits.get(at) ?? 0) + 1);
    if (pairs.get(key) > meetings || visits.get(at) > Math.ceil(meetings / 2)) return null;
  }
  return clubsOf(phase).size === size ? phase : null;
}

/** The matches that follow a round-robin while each club stays in its group: until a pair meets again or two groups meet. */
function groupPhase(matches, size) {
  const group = new Map(), met = new Set(), phase = [], find = (id) => group.get(id) ?? [id];
  for (const m of matches) {
    const joined = [...new Set([...find(m.home.id), ...find(m.away.id)])];
    if (joined.length > size || met.has(pairOf(m) + m.home.id)) break;
    met.add(pairOf(m) + m.home.id);
    for (const id of joined) group.set(id, joined);
    phase.push(m);
  }
  return { phase, groups: [...new Set(group.values())] };
}

/** One championship: its round-robin, and the group phase once drawn. Null when the calendar does not follow the format. */
function championship(matches, meetings, halves = false) {
  const first = roundRobin(matches, meetings);
  if (!first) return null;
  const clubs = clubsOf(first), rest = matches.filter((m) => !first.includes(m));
  // In a season of two halves, a group meets once and the next half follows; else the group phase is all that is left.
  const once = [];
  if (halves) {
    const met = new Set();
    for (const m of rest) {
      if (met.has(pairOf(m))) break;
      met.add(pairOf(m));
      once.push(m);
    }
  }
  const { phase, groups } = groupPhase(halves ? once : rest, Math.max(6, clubs.size - 6));
  const whole = groups.length === 2 && groups[0].length + groups[1].length === clubs.size;
  return { clubs, first, second: whole ? phase : [], groups: whole ? groups : [], rest: whole ? rest.slice(phase.length) : rest };
}

function completeCyprusGroups({ first, groups, second, rest }) {
  if (rest.length || groups.length !== 2 || !groups.some((ids) => ids.length === 6)) return false;
  // Only a full home-and-away calendar can confirm a void league fixture (2022/23).
  const withVoid = first.some((m) => m.status === "canceled");
  return groups.every((ids) => {
    const games = second.filter((m) => ids.includes(m.home.id));
    // The bottom eight met once in 2025/26.
    const pairs = ids.length * (ids.length - 1) / 2;
    const legs = !withVoid && ids.length === 8 && games.length === pairs ? 1 : 2;
    return games.length === legs * pairs && games.every(settled) && roundRobin(games, legs, ids.length);
  });
}

function tablesOf({ clubs, first, second, groups }, names, stage, regular, tie) {
  const table = (name, rows, of) => ({ name, rows, ...(of && { stage: of }) });
  const whole = ranked(first, clubs, 1, undefined, tie);
  if (!groups.length || !second.some(settled)) return [table("", whole, regular ?? stage)];
  // The group of the leader first; the places go on from one group to the next.
  const place = new Map(whole.map((row) => [row.id, row.position]));
  const ordered = [...groups].sort((a, b) => Math.min(...a.map((id) => place.get(id))) - Math.min(...b.map((id) => place.get(id))));
  let from = 1;
  const split = ordered.map((ids, n) => {
    const rows = ranked([...first, ...second], new Map(ids.map((id) => [id, clubs.get(id)])), from, undefined, tie);
    from += rows.length;
    return table(names[n], rows, stage);
  });
  return regular ? [...split, table("", whole, regular)] : split;
}

/**
 * The tables of a season of `league`, the running phase first, as /api/standings gives them; null when its matches do not
 * follow the known format, or when a result is missing for more than a week (nothing is then shown). `matches`: [{day, status,
 * home: {id, name, imageUrl, score}, away}], `today`: "2026-12-24".
 */
export function splitTables(league, matches, today, season) {
  const format = SPLIT_LEAGUES[league];
  if (!format) return null;
  const played = matches.filter((m) => m.status !== "canceled").sort((a, b) => a.day.localeCompare(b.day) || String(a.id).localeCompare(String(b.id)));
  const week = new Date(Date.parse(today) - 7 * 86_400_000).toISOString().slice(0, 10);
  if (!played.some(settled) || played.some((m) => m.day < week && !settled(m) && m.status !== "postponed")) return null;
  if (format.championship) {
    // The last matches of the season that make a whole round-robin, with or without its final.
    for (const day of new Set(played.map((m) => m.day))) {
      const late = played.filter((m) => m.day >= day);
      // Never use a marked final to replace the meeting of the same two
      // teams in the league. Older feeds have no marker on the decider.
      const phases = late.at(-1)?.playoff ? [late.slice(0, -1)] : [late, late.slice(0, -1)];
      for (const phase of phases) {
        const clubs = clubsOf(phase);
        if (clubs.size > 5 && phase.length === (clubs.size * (clubs.size - 1)) / 2 && new Set(phase.map(pairOf)).size === phase.length) {
          // The 2021 championship was cancelled. Only the South Central Series
          // was played, with its own final. https://www.nzfootball.co.nz/newsarticle/110526
          const year = Number(String(season || day).slice(0, 4));
          const name = year === 2021 ? "South Central Series" : "";
          const tie = year <= 2022 ? byMeetings : byDifference;
          return phase.some(settled) ? [{ name, rows: ranked(phase, clubs, 1, undefined, tie) }] : null;
        }
      }
    }
    return null;
  }
  const year = Number(String(season || played[0].day).slice(0, 4));
  const closed = today >= (year + 1) + "-07-01";
  if (!format.halves) {
    // A void match can fill a scheduled slot without earning any points.
    // Test the whole schedule first, before a later game between the same
    // clubs can move from a group to the league. Require both groups in full.
    let withVoid;
    if (matches.length === played.length + 1 && played.every(settled)) {
      const fixture = matches.find(m => m.status === "canceled");
      const scheduled = [...matches].sort((a, b) => a.day.localeCompare(b.day) || String(a.id).localeCompare(String(b.id)));
      const all = championship(scheduled, format.meetings);
      if (all?.first.includes(fixture)) withVoid = all;
    }
    const found = withVoid ?? championship(played, format.meetings);
    if (!found || found.first.some((m) => m.playoff)) return null;
    if (closed && !withVoid && !found.first.every(settled)) return null;
    if ((closed || withVoid) && !completeCyprusGroups(found)) return null;
    return tablesOf(found, format.groups, format.stages[1], format.stages[0]);
  }
  if (year < format.halvesFrom) {
    // The old Maltese league had a home and return leg. Twelve clubs also
    // played one full round in two groups. A European decider contributes no points.
    if (!played.every(settled)) return null;
    const league = championship(played, 2);
    if (!league) return null;
    if (league.clubs.size === 12) {
      if (league.groups.length !== 2 || league.groups.some((g) => g.length !== 6) ||
          league.groups.some((g) => !roundRobin(league.second.filter((m) => g.includes(m.home.id)), 1, g.length))) return null;
    } else {
      // With no round labels an isolated extra tie after the final matchday can replace
      // a missing home leg, including its venue. Hold that ambiguous history.
      const last = league.first.at(-1), previous = league.first.at(-2);
      if (!last.round && previous && Date.parse(last.day) - Date.parse(previous.day) > 7 * 86400000) return null;
      if (league.groups.length || league.rest.length > 1) return null;
    }
    return tablesOf(league, format.groups, "playoffs", "regular", byMeetings);
  }
  const decision = DECIDERS[league + "|" + year];
  const rounds = decision ? played.filter(m => m.day < decision.day) : played;
  const opening = championship(rounds, format.meetings, true);
  if (!opening) return null;
  const closing = opening.groups.length && opening.rest.some(settled) ? championship(opening.rest, format.meetings, true) : null;
  if (opening.rest.some(settled) && opening.groups.length && !closing) return null;
  // An archive can hold the intact opening round alone. Once games from
  // the groups are present, complete each group of the finished season.
  if (rounds.length > opening.first.length && closed) {
    const complete = half => half && half.groups.length === 2 && half.first.every(settled) &&
      half.groups.every(ids => {
        const games = half.second.filter(m => ids.includes(m.home.id));
        return ids.length === 6 && games.length === 15 && games.every(settled) && roundRobin(games, 1, ids.length);
      });
    if (!complete(opening) || !complete(closing)) return null;
  }
  const last = closing ? tablesOf(closing, format.groups, format.halves[1]) : [];
  applyDecider(decision, last);
  return [...last, ...tablesOf(opening, format.groups, format.halves[0])];
}

// A deciding match settles a tied place, never a seventeenth league result.
// The subsequent relegation playoff between the same two teams is separate.
// https://matchcentre.mfa.com.mt/match/52751078 · https://www.rsssf.org/tablesm/malt2026.html
const DECIDERS = {
  "l_v0000310|2025": { day: "2026-05-05", position: 10, winner: "t_v0018554", other: "t_v0017671", played: 16, points: 15 },
};
function applyDecider(decision, closing) {
  if (!decision || closing.length !== 2) return;
  const { position, winner, other, played, points } = decision;
  const rows = closing[1].rows;
  const tied = rows.filter(r => r.points === points);
  if (tied.length !== 2 || !rows.every(r => r.played === played) ||
      tied[0].position !== position || tied[1].position !== position + 1 ||
      tied[0].id !== other || tied[1].id !== winner) return;
  const i = rows.indexOf(tied[0]);
  rows.splice(i, 2, { ...tied[1], position }, { ...tied[0], position: position + 1 });
}
