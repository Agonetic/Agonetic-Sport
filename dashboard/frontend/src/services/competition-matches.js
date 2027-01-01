import { parisDay, validDay, withoutResult } from "./fixtures.js";

const midnight = /T00:00(:00(\.0+)?)?Z$/;
const kickoffUtc = (m) => m.timeUtc || m.time_utc || "";

// Five fixtures sharing midnight UTC indicate an unset time (§ 73). A lone
// midnight can be a real evening kickoff in the Americas.
export function sharedMidnights(matches, timeOf = kickoffUtc) {
  const count = new Map();
  const shared = new Set();
  for (const match of matches) {
    const time = timeOf(match);
    if (!midnight.test(time)) continue;
    const n = (count.get(time) || 0) + 1;
    count.set(time, n);
    if (n === 5) shared.add(time);
  }
  return shared;
}

export function withoutUnsetTimes(matches) {
  const shared = sharedMidnights(matches);
  return matches.map((m) =>
    shared.has(kickoffUtc(m))
      ? {
          ...m,
          date: m.date || kickoffUtc(m).slice(0, 10),
          timeUtc: null,
          time_utc: null,
        }
      : m,
  );
}

/** Null while the season's other kickoffs are still loading. */
export function unsetTime(match, matches) {
  const time = kickoffUtc(match);
  if (!midnight.test(time)) return false;
  return matches ? sharedMidnights(matches).has(time) : null;
}

function matchStatus(match) {
  if (match.status) return match.status;
  if (match.finished === true) return "finished";
  if (match.finished === false) return "not_started";
  return "unknown";
}

/** Only offset-bearing timestamps have an unambiguous kickoff time. */
export function competitionKickoff(match) {
  const timestamp = match?.time_utc || match?.timeUtc;
  const parsed =
    typeof timestamp === "string" &&
    /T.*(?:Z|[+-]\d{2}:\d{2})$/i.test(timestamp)
      ? Date.parse(timestamp)
      : NaN;
  return Number.isFinite(parsed) ? parsed : null;
}

function matchDate(match) {
  const timestamp = match.time_utc || match.timeUtc;
  const day = validDay(match.date)
    ? match.date
    : typeof timestamp === "string" && validDay(timestamp.slice(0, 10))
      ? timestamp.slice(0, 10)
      : null;
  return { day, time: competitionKickoff(match) };
}

export function upcomingCompetitionMatches(matches, now) {
  const today = parisDay(now);
  return orderCompetitionMatches(matches, {
    status: "not_started",
    now,
  }).filter((match) => {
    const kickoff = competitionKickoff(match);
    return kickoff !== null
      ? kickoff > now
      : validDay(match.date) && match.date >= today;
  });
}

/** Results newest first; upcoming matches in the order they will be played, without those nobody gave a result to. */
export function orderCompetitionMatches(matches, { status, now = Date.now() }) {
  const direction = status === "not_started" ? 1 : -1;
  return (matches || [])
    .filter(
      (match) => matchStatus(match) === status && !withoutResult(match, now),
    )
    .map((match, index) => ({ match, index, ...matchDate(match) }))
    .sort((a, b) => {
      if (!a.day || !b.day) return a.day ? -1 : b.day ? 1 : a.index - b.index;
      const dayOrder = a.day.localeCompare(b.day);
      if (dayOrder) return direction * dayOrder;
      if (a.time === null || b.time === null)
        return a.time !== null ? -1 : b.time !== null ? 1 : a.index - b.index;
      return direction * (a.time - b.time) || a.index - b.index;
    })
    .map(({ match }) => match);
}
