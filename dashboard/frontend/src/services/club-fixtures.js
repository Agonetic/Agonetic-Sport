export function isFinished(match) {
  return (
    match.status === "finished" || (!match.status && match.finished === true)
  );
}

/** Match history also accepts already converted image URLs in raw fixtures. */
export function fixtureSides(match, acceptAliases = false) {
  const side = (team, score) => ({
    ...team,
    imageUrl: acceptAliases
      ? team?.image_url || team?.imageUrl
      : team?.image_url,
    score,
  });
  return {
    home: side(match.home_team, match.score_home),
    away: side(match.away_team, match.score_away),
  };
}

/** A club may be present in the fixture list without a detailed match yet. */
export function fixtureClub(fixtures, id, countries = {}, competitions = []) {
  if (!id) return null;
  for (const match of fixtures || []) {
    const team = [match.home_team, match.away_team].find(
      (item) => item?.id === id,
    );
    if (!team?.name) continue;
    const leagueId = match.league?.id || match.leagueId;
    const competition = competitions.find((item) => item.id === leagueId);
    return {
      ...team,
      imageUrl: team.imageUrl || team.image_url,
      country: countries[id] || competition?.country || "unknown",
      league: match.league?.name || competition?.name || "",
    };
  }
  return null;
}
