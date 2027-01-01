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
