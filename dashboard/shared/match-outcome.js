/**
 * What a match's chances were worth: win, draw and loss, and the points they give on average.
 *
 * The base counts them shot by shot (agg.match_xpts_v3, migration 259) and the Read API sends them on each played match
 * as `outcome`: [home win, draw, away win]. Every page reads those, so that a club has one total of expected points on
 * the site. A match sent without them (an older answer, still in a cache) is worked out from the two sides' xG.
 */

/** Poisson probabilities of 0 to n goals at a rate, n = ⌈rate + 12√rate + 12⌉: the goals left out weigh less than 1e-12
 * (VI-23 B6). */
function poisson(lambda) {
  const n = Math.ceil(lambda + 12 * Math.sqrt(lambda) + 12);
  const out = new Array(n + 1);
  let p = Math.exp(-lambda);
  for (let k = 0; k <= n; k++) {
    out[k] = p;
    p = (p * lambda) / (k + 1);
  }
  return out;
}

/** Win, draw and loss of one side from what each side's number of goals is worth, summed apart, then shared out over their
 * total. */
export function chancesOfGoals(own, other) {
  let win = 0,
    draw = 0,
    loss = 0;
  own.forEach((p, i) =>
    other.forEach((q, j) => {
      if (i > j) win += p * q;
      else if (i === j) draw += p * q;
      else loss += p * q;
    }),
  );
  const total = win + draw + loss;
  return {
    win: win / total,
    draw: draw / total,
    loss: loss / total,
    xpts: (3 * win + draw) / total,
  };
}

/** The largest xG a side may have (an engineering guard, not a sporting limit: no match nears it). */
const MAX_XG = 100;
const possible = (xg) => Number.isFinite(xg) && xg >= 0 && xg <= MAX_XG;

/** The chances of a match known by its two totals of xG alone, each side scoring Poisson(xG) goals: the law of agg.xpts_v3.
 * Null for an xG that is not a number in [0, MAX_XG]. */
export function outcomeChances(xgFor, xgAgainst) {
  return possible(xgFor) && possible(xgAgainst)
    ? chancesOfGoals(poisson(xgFor), poisson(xgAgainst))
    : null;
}

/** The chances of `side` ("home" or "away") in `match`, whose two xG the page knows: those of the base when the match
 * carries them. Null without both xG. */
export function matchChances(match, side, xgFor, xgAgainst) {
  if (!match.outcome || !possible(xgFor) || !possible(xgAgainst))
    return outcomeChances(xgFor, xgAgainst);
  const [home, draw, away] = match.outcome;
  const [win, loss] = side === "home" ? [home, away] : [away, home];
  return { win, draw, loss, xpts: 3 * win + draw };
}

/**
 * Expected positions for the league and Europe. The preview uses the same keys
 * in api.match_preview_bundle. Sum the four-decimal odds in whole units before
 * division so 1.09 over one game ties 3.27 over three. The paired goals are
 * PostgreSQL real aggregates.
 * A club with no measurements sorts after all clubs with one or more.
 */
export function rankExpectedPoints(clubs, perMatch = false) {
  const goalTotal = (n) => Number(Math.fround(n).toPrecision(6));
  const covered =
    !perMatch &&
    clubs.every((club) => club.pairedMatches === club.record.matches);
  clubs
    .map((club) => {
      const divisor = club.pairedMatches && (covered ? 1 : club.pairedMatches);
      return {
        club,
        points: divisor
          ? Math.round(club.pairedExpectedPoints * 1e4) / divisor
          : -Infinity,
        difference: divisor
          ? Math.fround(
              (goalTotal(club.pairedXgFor) - goalTotal(club.pairedXgAgainst)) /
                divisor,
            )
          : -Infinity,
      };
    })
    .sort(
      (a, b) =>
        b.points - a.points ||
        b.difference - a.difference ||
        (a.club.id < b.club.id ? -1 : a.club.id > b.club.id ? 1 : 0),
    )
    .forEach(({ club }, index) => (club.xptsPosition = index + 1));
}
