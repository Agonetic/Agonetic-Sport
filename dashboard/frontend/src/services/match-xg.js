// The one xG of a match and its name (docs/FAILURE_MODES_MATCH_XG.md). A file of its own: small, and read by views that
// do not need the rest of match-summary.js.
import { neverMeasured } from "./measured-xg.js";

/** The xG of each side over the match, as the calendar, the standings and the players' pages count it. */
export function teamXg(match) {
  const team = { home: match?.home?.xg, away: match?.away?.xg };
  return match?.coverage?.teamStatsReliable !== false &&
    Number.isFinite(team.home) &&
    Number.isFinite(team.away)
    ? team
    : null;
}

/** The match's total: the team figure, or the sum of its shots without one (docs/FAILURE_MODES_MATCH_XG.md). */
export const matchXg = (review, replay) =>
  teamXg(review.match) ?? replay?.total ?? null;

/** Whether two totals of a match differ by more than their rounding: the reader then gets both, each under its name. */
export const xgApart = (one, other) =>
  ["home", "away"].some(
    (side) => Math.round(Math.abs(one[side] - other[side]) * 1000) > 20,
  );

/**
 * What part of a side's xG some of its shots make, in percent: of `team`, the match's own figure, or without it, over a
 * half for instance, of `sum`, what the side's shots add up to. The source measures shots and teams apart: where these
 * shots alone reach the team's figure, no part is given.
 */
export function xgShare(xg, side, sum, team) {
  const share = (100 * xg) / (team ?? sum)[side];
  return Number.isFinite(share) && !(team && share >= 99.5) ? share : null;
}

/** What the page calls the figure of its shots: Agonetic's own is named when it stands in for the source's. */
export const xgName = (read, td) =>
  read?.xgModel === "vega" ? td("match.xgVega") : "xG";

const list = (value) => (Array.isArray(value) ? value : []);
const isXg = (item) => /^(?:expected_|xg_and_xa$)/.test(item?.key);
const isShots = (item) => item?.key === "total_shots";

/** One family of a match, its teams' statistics or its players', without the xG that was never measured (XG-10). */
export function measuredFamily(data) {
  if (Array.isArray(data)) {
    const figures = data
      .map((player) =>
        list(player?.stats).flatMap((group) =>
          Object.values(group?.stats || {}),
        ),
      )
      .filter((items) => items.some(isXg));
    if (
      !neverMeasured(
        figures.flatMap((items) =>
          items.filter(isXg).map((item) => item.stat?.value),
        ),
        figures.map((items) => items.find(isShots)?.stat?.value),
      )
    )
      return data;
    return data.map((player) => ({
      ...player,
      stats: list(player?.stats).map((group) => ({
        ...group,
        stats: Object.fromEntries(
          Object.entries(group?.stats || {}).filter(([, item]) => !isXg(item)),
        ),
      })),
    }));
  }
  const items = list(data?.periods).flatMap((period) =>
    list(period?.groups).flatMap((group) => list(group?.items)),
  );
  const sides = (kind) =>
    items.filter(kind).flatMap((item) => [item.home, item.away]);
  if (!neverMeasured(sides(isXg), sides(isShots))) return data;
  const periods = data.periods
    .map((period) => ({
      ...period,
      groups: list(period?.groups)
        .map((group) => ({
          ...group,
          items: list(group?.items).filter((item) => !isXg(item)),
        }))
        .filter((group) => group.items.length),
    }))
    .filter((period) => period.groups.length);
  return { ...data, periods };
}
