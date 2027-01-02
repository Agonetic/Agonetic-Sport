// The clubs of « Styles de jeu »: six measures and a level each, worked out once by the site for everyone
// (app/api/styles, docs/FAILURE_MODES_TOOLS.md SP-10).
import { leagueLevels } from "./club-evolution.js";

export const STYLE_KEYS = [
  "possession",
  "fieldTilt",
  "directness",
  "crosses",
  "setShare",
  "defActions",
];

/** What the map is drawn from (style-atlas.js), out of the leagues' cohorts. */
export function styleEntries(cohorts, leagues = []) {
  if (
    !leagues.every(
      (l) => cohorts?.find((c) => c.league.id === l.id)?.clubs.length,
    )
  )
    return [];
  return cohorts.flatMap(({ league, clubs }) => {
    const { level } = leagueLevels(clubs);
    return clubs.map(({ id, name, imageUrl, values }) => ({
      club: { id, name, imageUrl, league: { id: league.id }, values },
      level: level.get(id),
    }));
  });
}

/** `leagues`: all of those the map compares; none may be missing. */
export function packStyles(cohorts, leagues) {
  const entries = styleEntries(cohorts, leagues);
  if (!entries.length)
    throw Object.assign(new Error("No clubs"), { absent: true });
  return {
    clubs: entries.map(({ club, level }) => [
      club.id,
      club.name,
      club.imageUrl,
      club.league.id,
      level,
      ...STYLE_KEYS.map((key) => club.values[key]),
    ]),
  };
}

export function unpackStyles(body) {
  // A list kept from before a measure came or went would give its figures the wrong names.
  if (body?.clubs?.[0]?.length !== 5 + STYLE_KEYS.length)
    throw new Error("No clubs");
  return body.clubs.map(([id, name, imageUrl, league, level, ...values]) => ({
    club: {
      id,
      name,
      imageUrl,
      league: { id: league },
      values: Object.fromEntries(STYLE_KEYS.map((key, i) => [key, values[i]])),
    },
    level,
  }));
}
