/**
 * A season's matches by club, and the competitions a club plays them in. Apart from club-analysis.js, which measures and
 * formats a club's season: what only needs to know its league (report-data.js, through club-league.js) imports none of
 * that.
 */
const cache = new WeakMap();

export function normalizedFixture(match) {
  return match.home
    ? match
    : {
        ...match,
        leagueId: match.league?.id,
        league: match.league?.name,
        timeUtc: match.time_utc,
        home: {
          ...match.home_team,
          imageUrl: match.home_team?.image_url,
          score: match.score_home,
        },
        away: {
          ...match.away_team,
          imageUrl: match.away_team?.image_url,
          score: match.score_away,
        },
      };
}

export function clubMatchIndex(data) {
  if (cache.has(data)) return cache.get(data);
  const matches = new Map();
  for (const raw of [...(data.fixtures || []), ...(data.matches || [])]) {
    const match = normalizedFixture(raw);
    if (!match.id || !match.home?.id || !match.away?.id) continue;
    const previous = matches.get(match.id);
    matches.set(
      match.id,
      previous
        ? {
            ...previous,
            ...match,
            home: {
              ...previous.home,
              ...match.home,
              score: match.home.score ?? previous.home.score,
            },
            away: {
              ...previous.away,
              ...match.away,
              score: match.away.score ?? previous.away.score,
            },
          }
        : match,
    );
  }
  const byClub = new Map();
  for (const match of matches.values())
    for (const team of [match.home, match.away]) {
      if (!byClub.has(team.id)) byClub.set(team.id, []);
      byClub.get(team.id).push(match);
    }
  const value = { matches: [...matches.values()], byClub };
  cache.set(data, value);
  return value;
}

/** Competitions the club played this season, most played first. */
export function clubCompetitions(data, clubId) {
  const counts = new Map();
  for (const match of clubMatchIndex(data).byClub.get(clubId) || []) {
    if (!match.leagueId) continue;
    const entry = counts.get(match.leagueId) || {
      id: match.leagueId,
      name: match.league || match.leagueId,
      matches: 0,
      finished: 0,
    };
    entry.matches++;
    if (match.status === "finished") entry.finished++;
    counts.set(match.leagueId, entry);
  }
  return [...counts.values()].sort(
    (a, b) => b.finished - a.finished || a.name.localeCompare(b.name, "fr"),
  );
}
