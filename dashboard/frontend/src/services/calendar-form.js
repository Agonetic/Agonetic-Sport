import { fixtureMoment } from "./calendar-week.js";
import { validDay } from "./fixtures.js";

/**
 * The leagues with an official table: the ids of sportscore-standings.js alone. That file also has the addresses the
 * tables are read at, two thirds of its weight, and the schedule's code is on every match page. A test holds the two
 * together (tests/sportscore-standings.test.mjs).
 */
export const OFFICIAL_LEAGUES = new Set(
  `l_0275VP l_0aEfof l_0ahLw8 l_0ALvwF l_0bfbkO l_0eg6C9 l_0ErfuF l_0F4I4F l_0jy5yE l_0kSJLz l_0Lpz1f l_0S1uaf
l_0uqFK8 l_16Sq13 l_1BFfna l_1D8Xrl l_1dmt9H l_1eJSA7 l_1Isor4 l_1LMdEO l_1pQOHK l_1TTHxD l_1W6idJ l_1XLtP0
l_1xXulJ l_214sqK l_2L6d1F l_2Mh0jT l_2tFk9k l_2WZ2tt l_2xBPKk l_38d9HA l_3Ci5Cg l_3FJFUl l_3hvsne l_3kyHLd
l_3qUkB8 l_3UiOcj l_3v84VE l_3wr44B l_3xwVF2 l_3yVUAO l_3zsMpo l_45VZuL l_47077Y l_49KZaB l_49Zmno l_4auCPk
l_4d6Bwl l_4DWyTT l_4H43wr l_4MPd7x l_4MU9Yh l_4QexZg l_4V6jPs l_4WFCIZ l_MLS27S l_v0000260 l_v0000265
l_v0000267 l_v0000270 l_v0000308 l_v0000312 l_v0000332 l_v0000344`.split(/\s/),
);

// A match-nav resource contains one competition and season, including later rounds.
// Use the Schedule's Paris date boundary, even when the viewer's clock is elsewhere.
// `taken`: the points the league took, by club. Its table does not say when: a club it docked has no points (null) in a
// count that stops before its last match.
export function calendarForm(matches, fixture, through, taken = new Map()) {
  const ids = [fixture.home_team?.id, fixture.away_team?.id];
  const played = [];
  const since = new Set();
  const seen = new Set();
  for (const match of matches) {
    const { id, status, home, away } = match;
    if (
      !id ||
      seen.has(id) ||
      status !== "finished" ||
      !home?.id ||
      !away?.id ||
      ![home.score, away.score].every(Number.isFinite) ||
      !(ids.includes(home.id) || ids.includes(away.id))
    )
      continue;
    const { day, kickoff } = fixtureMoment({
      date: match.date,
      time_utc: match.timeUtc,
    });
    if (!validDay(day)) continue;
    if (id === fixture.id || day > through) {
      since.add(home.id).add(away.id);
      continue;
    }
    seen.add(id);
    played.push({ id, day, kickoff, home, away });
  }
  played.sort(
    (a, b) =>
      a.day.localeCompare(b.day) ||
      (a.kickoff ?? Infinity) - (b.kickoff ?? Infinity),
  );
  return ids.map((id) => {
    const results = [],
      recent = [];
    let points = 0,
      goals = 0,
      xg = 0,
      xga = 0,
      paired = 0;
    for (const { id: matchId, home, away } of played) {
      if (home.id !== id && away.id !== id) continue;
      const [team, opponent] = home.id === id ? [home, away] : [away, home];
      const difference = team.score - opponent.score;
      recent.push(matchId);
      results.push(difference > 0 ? "W" : difference < 0 ? "L" : "D");
      points += difference > 0 ? 3 : difference < 0 ? 0 : 1;
      goals += team.score;
      if (Number.isFinite(team.xg) && Number.isFinite(opponent.xg)) {
        paired++;
        xg += team.xg;
        xga += opponent.xg;
      }
    }
    const count = results.length,
      docked = taken.get(id) ?? 0;
    return {
      played: count,
      points: docked && since.has(id) ? null : points - docked,
      form: results.slice(-5),
      recent: recent.slice(-5),
      goals: count ? goals / count : null,
      xg: paired ? xg / paired : null,
      xga: paired ? xga / paired : null,
    };
  });
}
