/**
 * The season of a club that plays a calendar-year one, and of its players. From January to June the site is on 2026/2027 while Palmeiras plays 2027, filed under
 * 2027/2028: the manifest names the clubs already playing there (`clubsAhead`, backend/api/src/routes/system.mjs). Without it, every season
 * below is the one given. docs/audits/2026-12-25/FAILURE_MODES_CLUB_CALENDAR_YEAR.md.
 */

/** The season a club's page opens on, for a visitor on `season`. A past season is kept. */
export function clubSeason(manifest, id, season) {
  const ahead = manifest?.clubsAhead,
    site = manifest?.defaultSeason;
  if (!ahead || (season !== site && season !== ahead.season)) return season;
  return ahead.clubs.includes(id) ? ahead.season : site;
}

/** The season a page shows: the address's, else the one remembered for the page or the site's, by the club when it is one's (`club`). */
export function pageSeason(manifest, { asked, remembered, club }) {
  const valid = (value) => manifest?.seasons.some((s) => s.id === value);
  if (valid(asked)) return asked;
  const season = valid(remembered) ? remembered : manifest?.defaultSeason;
  return club ? clubSeason(manifest, club, season) : season;
}

/** Whether a page's season is remembered for the next one: not the one its club, or its player, alone is on. */
export function keepsSeason(manifest, { club, player, season }) {
  return !((club || player) && season === manifest?.clubsAhead?.season);
}

/**
 * The season a link carries, from a page on `season` (`club`, `player`: the one whose page is open). Another club opens on its own season, a
 * list on the site's; a season the visitor chose for the open club stays. A player's link names none ("") from the site's season: the
 * manifest cannot name the players, his page finds his season (playsAhead).
 */
export function linkSeason(manifest, { season, page, id, club, player }) {
  const ahead = manifest?.clubsAhead,
    site = manifest?.defaultSeason;
  if (!ahead || (club && clubSeason(manifest, club, season) !== season))
    return season;
  const own = (club || player) && season === ahead.season;
  if (!id) return own ? site : season;
  if (page === "/clubs") return clubSeason(manifest, id, season);
  return page === "/joueurs" &&
    id !== player &&
    (season === site || (player && own))
    ? ""
    : season;
}

// A player's matches with minutes: a bench gives his page nothing to show.
const played = (rows, from = "") =>
  (rows || []).filter((row) => row.minutes > 0 && row.date >= from);

/**
 * A competition already indexed in the other season warrants a comparison. Without
 * the index, a single appearance in a month followed by a missed week can be the
 * last one before a transfer. A regular still needs only his current season.
 */
export function mayPlayAhead(
  manifest,
  rows,
  now = Date.now(),
  indexed = false,
) {
  const ahead = manifest?.clubsAhead;
  if (!ahead || !manifest.seasons?.some((entry) => entry.id === ahead.season))
    return false;
  const since = (days) =>
    new Date(now - days * 86_400_000).toISOString().slice(0, 10);
  const recent = played(rows, since(30));
  return (
    indexed ||
    !recent.length ||
    (recent.length === 1 && recent[0].date < since(7)) ||
    played(rows).some((row) => ahead.clubs.includes(row.teamId))
  );
}

/** Whether a player's page opens on the next season (`next`: his matches there): as a club's, more matches there since 1 January, one of
 * them for a club that is on it. docs/audits/2026-12-26/FAILURE_MODES_PLAYER_CALENDAR_YEAR.md. */
export function playsAhead(manifest, rows, next) {
  const ahead = manifest?.clubsAhead,
    there = played(next);
  return Boolean(
    ahead &&
    there.some((row) => ahead.clubs.includes(row.teamId)) &&
    there.length > played(rows, `${ahead.season.slice(0, 4)}-01-01`).length,
  );
}

/**
 * The club's own ground: that of its last home match in its league. A final on neutral ground names a « home »
 * side too (PSG in Qatar, 16 Dec 2026); without a league match, the last home match.
 */
export function clubGround(rows, league) {
  const home = rows.filter((row) => row.side === "home" && row.match.stadium);
  return (
    (home.findLast((row) => row.match.leagueId === league?.id) || home.at(-1))
      ?.match.stadium ?? null
  );
}
