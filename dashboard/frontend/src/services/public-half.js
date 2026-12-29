/**
 * The half of an answer that everyone reads (docs/COMPTES_SITE.md section 16). The read API gives the rest with
 * `depth=full` alone, which the gate refuses without the plan. An API older than this site gives everything at once: the
 * same figures are taken out here until the plan is known to open them, so that a page never draws what it does not sell.
 */
import { isCoreStat } from "../../../shared/core-stats.js";
import { EMPTY_ADVANCED } from "./advanced-filters.js";
import { SCOUT_METRICS } from "./scouting.js";

const chances = ({ home, draw, away }) => ({ home, draw, away });

/** A match's forecast: its three chances. */
export const publicForecast = (answer) =>
  answer?.forecast
    ? {
        ...answer,
        forecast: chances(answer.forecast),
        ...(answer.lineups?.forecast && {
          lineups: {
            ...answer.lineups,
            forecast: chances(answer.lineups.forecast),
          },
        }),
      }
    : answer;

/** What is known before a match (/api/matches/{id}/preview) without its styles: the reserved parts the API names. */
export const publicInsights = (insights) => {
  if (!insights) return insights;
  const { matchup: _, style: __, similarSides: ___, ...open } = insights;
  return open;
};

const likeliest = (places) => {
  const best = Math.max(0, ...(places || []));
  return best > 0 ? places.indexOf(best) + 1 : null;
};
/** A season's projection: each club's points and the place it takes most often. */
export const publicProjection = (projection) =>
  projection?.teams
    ? {
        ...projection,
        teams: projection.teams.map(({ places, stages: _, ...team }) => ({
          ...team,
          place: team.place ?? likeliest(places),
        })),
      }
    : projection;

/** A season's profile (season-player.js): the main figures. */
export const publicProfile = (profile) =>
  profile?.stats
    ? {
        ...profile,
        stats: Object.fromEntries(
          Object.entries(profile.stats).filter(
            ([key]) => key === "finishing" || isCoreStat(key),
          ),
        ),
      }
    : profile;

/**
 * The filters anyone may use on the players: a position, a grade, a score. The others go with every figure
 * (backend/api/src/routes/players.mjs, refuseReserved): an address that holds one shows the whole season without the plan.
 */
export const publicFilters = (advanced) => ({
  ...EMPTY_ADVANCED,
  positions: advanced.positions,
  grade: advanced.grade,
  minScore: advanced.minScore,
});

/** Of these figures, those to draw: all of them with the plan. */
export const openKeys = (keys, open) => (open ? keys : keys.filter(isCoreStat));

/** A column of the directory anyone may read: a main figure, or none of a profile's figures (a score, a grade). */
export const isOpenColumn = (key, open) =>
  open || !SCOUT_METRICS[key] || isCoreStat(key);

/** The sample of a compared player without the conditions a plan opens: his whole season. */
export const publicSample = ({ league, leagues, focus }) => ({
  role: "all",
  venue: "all",
  result: "all",
  from: "",
  to: "",
  league,
  focus,
  ...(leagues && { leagues }),
});
