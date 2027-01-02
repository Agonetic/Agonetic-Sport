/**
 * Pure European club pool aggregation & reconstruction shared between the Read API
 * (GET /api/clubs/europe/summary) and the dashboard frontend (services/club-scout.js).
 *
 * Keeps exact metric, expected-points (match-outcome.js), coverage, paired-support, position,
 * centile, phase and Agonetic-index parity with club-scout.js while replacing 10 raw
 * /api/clubs/europe/matches downloads (~2.3 MB) with one compact summary payload.
 */
import { matchChances, rankExpectedPoints } from "./match-outcome.js";

export const CLUB_STATS = {
  xg: "expected_goals",
  npxg: "expected_goals_non_penalty",
  xgOpen: "expected_goals_open_play",
  xgSet: "expected_goals_set_play",
  xgot: "expected_goals_on_target",
  shots: "total_shots",
  sot: "ShotsOnTarget",
  shotsIn: "shots_inside_box",
  shotsOut: "shots_outside_box",
  bigChances: "big_chance",
  bigMissed: "big_chance_missed_title",
  possession: "BallPossesion",
  passes: "passes",
  passesAccurate: "accurate_passes",
  oppHalfPasses: "opposition_half_passes",
  ownHalfPasses: "own_half_passes",
  longBalls: "long_balls_accurate",
  crosses: "accurate_crosses",
  touchesBox: "touches_opp_box",
  dribbles: "dribbles_succeeded",
  duels: "duel_won",
  groundDuels: "ground_duels_won",
  aerials: "aerials_won",
  tackles: "matchstats.headers.tackles",
  interceptions: "interceptions",
  clearances: "clearances",
  blocks: "shot_blocks",
  fouls: "fouls",
  yellow: "yellow_cards",
  red: "red_cards",
  corners: "corners",
  offsides: "Offsides",
  saves: "keeper_saves",
  distance: "physical_metrics_distance_covered",
  running: "physical_metrics_running",
  sprinting: "physical_metrics_sprinting",
  walking: "physical_metrics_walking",
  sprints: "physical_metrics_number_of_sprints",
};

// The summary reads only the statistics used by club indicators. The match
// endpoint and the detailed club profile also expose individual counts.
const detailOnly = new Set([
  "bigMissed",
  "blocks",
  "clearances",
  "dribbles",
  "groundDuels",
  "offsides",
  "saves",
  "shotsOut",
]);
export const EUROPE_STATS = Object.fromEntries(
  Object.entries(CLUB_STATS).filter(([name]) => !detailOnly.has(name)),
);

const finite = (v) => typeof v === "number" && Number.isFinite(v);
const num = (v) => (finite(v) ? v : null);
const count = (v) => (Number.isInteger(v) && v >= 0 ? v : null);
const known = (...values) => values.every(finite);

/**
 * The match's own goals, as every match record carries them on each side (`ownGoalsFor`, the
 * opponent's own goals in that side's score: api.match_scoring, VI-23 stage 8, FAILURE_MODES §17):
 * classified by the server from the goal events, whose team is the side credited. Null unless both
 * sides are known: the shot list never classifies a goal (production stores no FALSE on a goal
 * shot), and a « no goal, no own goal » rule would pick matches by their outcome.
 */
function scoringOf(row) {
  const ownGoalsFor = count(row.match?.[row.side]?.ownGoalsFor);
  const ownGoalsAgainst = count(row.opponent?.ownGoalsFor);
  return ownGoalsFor === null || ownGoalsAgainst === null
    ? null
    : { ownGoalsFor, ownGoalsAgainst };
}

/**
 * The club's penalty attempts, as the server counts them on the match's complete shot set
 * reconciled with its statistics, its score and its goal events (`penaltyAttempts`, stage 8,
 * §17): null when unknown — equal xG and non-penalty xG establish nothing (finding 15e).
 */
function penaltiesOf(row) {
  return count(row.match?.[row.side]?.penaltyAttempts);
}

/**
 * What a side's shots were worth once hit, penalties included: its own statistic leaves them out (`penaltyXgot`,
 * 363_penalty_xgot.sql), and the goals count them. Null when either is unknown. A record read before the API gave the field
 * (kept in a cache, or the site ahead of its API) keeps the figure it had: it names no penalty.
 */
const xgotWith = (stats, team) => {
  const penalties = team?.penaltyXgot === undefined ? 0 : team.penaltyXgot;
  return known(stats?.xgot, penalties) ? stats.xgot + penalties : null;
};
export const xgotAgainst = (row) => xgotWith(row.opp, row.opponent);
export const xgotFor = (row) => xgotWith(row.own, row.match?.[row.side]);

const meanOf = (value) => ({
  get: (rows) => {
    let total = 0;
    let n = 0;
    for (const row of rows) {
      const v = value(row);
      if (finite(v)) {
        total += v;
        n++;
      }
    }
    return n ? total / n : null;
  },
  count: (rows) => rows.filter((row) => finite(value(row))).length,
});

const ratioOf = (pair, scale = 100) => {
  const supported = (row) => {
    const p = pair(row);
    return p && finite(p[0]) && finite(p[1]) ? p : null;
  };
  return {
    get: (rows) => {
      let a = 0;
      let b = 0;
      for (const row of rows) {
        const p = supported(row);
        if (!p) continue;
        a += p[0];
        b += p[1];
      }
      return b > 0 ? (scale * a) / b : null;
    },
    count: (rows) => rows.filter(supported).length,
  };
};

const totalOf = (value) => ({
  get: (rows) => {
    const values = rows.map(value).filter(finite);
    return values.length ? values.reduce((a, b) => a + b, 0) : null;
  },
  count: (rows) => rows.filter((row) => finite(value(row))).length,
});

const own = (key) => (row) => row.own?.[key];
const opp = (key) => (row) => row.opp?.[key];
const share = (key) =>
  ratioOf((x) =>
    known(x.own?.[key], x.opp?.[key])
      ? [x.own[key], x.own[key] + x.opp[key]]
      : null,
  );

/**
 * Every club indicator. `better`: 1 when higher is better, -1 when lower is better, 0 for a
 * style indicator with no good or bad side. Each reads its own inputs only and stands on the
 * matches that know all of them (`count`): a missing input is never a 0, and an xG the
 * indicator does not read gates nothing (VI-23 B6, finding 8).
 */
export const POOL_METRICS = {
  ppm: { better: 1, ...meanOf((x) => x.points) },
  xpts: { better: 1, ...meanOf((x) => x.xpts) },
  goalsFor: { better: 1, ...meanOf((x) => x.gf) },
  goalsAgainst: { better: -1, ...meanOf((x) => x.ga) },
  xg: { better: 1, ...meanOf(own("xg")) },
  npxg: { better: 1, ...meanOf(own("npxg")) },
  xgOpen: { better: 1, ...meanOf(own("xgOpen")) },
  bigChances: { better: 1, ...meanOf(own("bigChances")) },
  shots: { better: 1, ...meanOf(own("shots")) },
  shotsOnTarget: { better: 1, ...meanOf(own("sot")) },
  xgPerShot: {
    better: 1,
    ...ratioOf((x) => {
      const penalties = penaltiesOf(x);
      return penalties === null || !known(x.own?.npxg, x.own?.shots)
        ? null
        : [x.own.npxg, x.own.shots - penalties];
    }, 1),
  },
  boxShots: { better: 1, ...ratioOf((x) => [x.own?.shotsIn, x.own?.shots]) },
  touchesBox: { better: 1, ...meanOf(own("touchesBox")) },
  finishing: {
    better: 1,
    ...meanOf((x) => {
      const scoring = scoringOf(x);
      return scoring && finite(x.own?.xg)
        ? x.gf - scoring.ownGoalsFor - x.own.xg
        : null;
    }),
  },
  keeper: {
    better: 1,
    ...meanOf((x) => {
      const scoring = scoringOf(x);
      const faced = xgotAgainst(x);
      return scoring && faced !== null
        ? faced - (x.ga - scoring.ownGoalsAgainst)
        : null;
    }),
  },
  conversion: {
    better: 1,
    ...ratioOf((x) => {
      const scoring = scoringOf(x);
      return scoring ? [x.gf - scoring.ownGoalsFor, x.own?.shots] : null;
    }),
  },
  xga: { better: -1, ...meanOf(opp("xg")) },
  npxga: { better: -1, ...meanOf(opp("npxg")) },
  shotsAgainst: { better: -1, ...meanOf(opp("shots")) },
  bigChancesAgainst: { better: -1, ...meanOf(opp("bigChances")) },
  touchesBoxAgainst: { better: -1, ...meanOf(opp("touchesBox")) },
  shotsOnTargetAgainst: { better: -1, ...meanOf(opp("sot")) },
  xgOpenAgainst: { better: -1, ...meanOf(opp("xgOpen")) },
  passesAgainst: { better: 0, ...meanOf(opp("passes")) },
  xgot: { better: 1, ...meanOf(own("xgot")) },
  placement: {
    better: 1,
    ...meanOf((x) => {
      const hit = xgotFor(x);
      return known(hit, x.own?.xg) ? hit - x.own.xg : null;
    }),
  },
  cleanSheets: {
    better: 1,
    ...ratioOf((x) => (finite(x.ga) ? [x.ga === 0 ? 1 : 0, 1] : null)),
  },
  possession: { better: 0, ...meanOf(own("possession")) },
  passes: { better: 0, ...meanOf(own("passes")) },
  passAccuracy: {
    better: 1,
    ...ratioOf((x) => [x.own?.passesAccurate, x.own?.passes]),
  },
  fieldTilt: { better: 1, ...share("oppHalfPasses") },
  boxShare: { better: 1, ...share("touchesBox") },
  directness: {
    better: 0,
    ...ratioOf((x) => [x.own?.longBalls, x.own?.passesAccurate]),
  },
  crosses: { better: 0, ...meanOf(own("crosses")) },
  // No judgement: a side that keeps the ball makes few tackles, so this is not how hard it presses (PSG came last of 31
  // while it won the most balls near the other goal in Ligue 1).
  ppda: {
    better: 0,
    ...ratioOf(
      (x) =>
        known(
          x.opp?.ownHalfPasses,
          x.own?.tackles,
          x.own?.interceptions,
          x.own?.fouls,
        )
          ? [
              x.opp.ownHalfPasses,
              x.own.tackles + x.own.interceptions + x.own.fouls,
            ]
          : null,
      1,
    ),
  },
  defActions: {
    better: 0,
    ...meanOf((x) =>
      known(x.own?.tackles, x.own?.interceptions, x.own?.possession) &&
      x.own.possession < 100
        ? ((x.own.tackles + x.own.interceptions) * 50) /
          (100 - x.own.possession)
        : null,
    ),
  },
  duels: { better: 1, ...share("duels") },
  aerials: { better: 1, ...share("aerials") },
  fouls: { better: 0, ...meanOf(own("fouls")) },
  xgSet: { better: 1, ...meanOf(own("xgSet")) },
  xgSetAgainst: { better: -1, ...meanOf(opp("xgSet")) },
  setShare: { better: 0, ...ratioOf((x) => [x.own?.xgSet, x.own?.xg]) },
  corners: { better: 1, ...meanOf(own("corners")) },
  cornersAgainst: { better: -1, ...meanOf(opp("corners")) },
  yellow: { better: -1, ...meanOf(own("yellow")) },
  red: { better: -1, ...totalOf(own("red")) },
  distance: {
    better: 0,
    ...meanOf((x) => (finite(x.own?.distance) ? x.own.distance / 1000 : null)),
  },
  running: {
    better: 0,
    ...meanOf((x) => (finite(x.own?.running) ? x.own.running / 1000 : null)),
  },
  sprinting: { better: 0, ...meanOf(own("sprinting")) },
  walking: {
    better: 0,
    ...meanOf((x) => (finite(x.own?.walking) ? x.own.walking / 1000 : null)),
  },
  sprints: { better: 0, ...meanOf(own("sprints")) },
};

export const SHOT_METRICS = ["xgPerShot", "finishing", "keeper", "conversion"];
const PHYSICAL_METRICS = [
  "distance",
  "running",
  "sprinting",
  "walking",
  "sprints",
];
const MIN_MEASURED = 5;
export const POOL_PHASES = [
  { key: "attack", keys: ["xg", "bigChances", "touchesBox", "xgPerShot"] },
  {
    key: "defence",
    keys: ["xga", "bigChancesAgainst", "touchesBoxAgainst", "shotsAgainst"],
  },
  { key: "control", keys: ["fieldTilt", "boxShare", "passAccuracy"] },
  { key: "pressing", keys: ["duels", "aerials"] },
  { key: "setpieces", keys: ["xgSet", "xgSetAgainst", "corners"] },
  { key: "finishing", keys: ["finishing", "keeper"] },
];

/** Share of `values` under `value`, from 0 to 100, ties for a half; turned over where less is `better` (-1). */
export function centile(values, value, better = 1) {
  if (value == null || values.length < 5) return null;
  let below = 0;
  let equal = 0;
  for (const v of values)
    if (v < value) below++;
    else if (v === value) equal++;
  const raw = Math.round((100 * (below + equal / 2)) / values.length);
  return better === -1 ? 100 - raw : raw;
}

export function median(values) {
  if (!values.length) return null;
  const s = [...values].sort((a, b) => a - b);
  const m = Math.floor(s.length / 2);
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
}

function quantile(sorted, q) {
  if (!sorted.length) return null;
  const pos = (sorted.length - 1) * q;
  const lo = Math.floor(pos);
  const hi = Math.ceil(pos);
  return sorted[lo] + (sorted[hi] - sorted[lo]) * (pos - lo);
}

const STAT_NAMES = new Map(
  Object.entries(EUROPE_STATS).map(([name, key]) => [key, name]),
);
const NO_STATS = Object.fromEntries(
  Object.keys(EUROPE_STATS).map((name) => [name, null]),
);
const matchStats = new WeakMap();

/** Both sides' statistics by name, read once a match: its two clubs ask for them. */
function statsOf(match) {
  let sides = matchStats.get(match);
  if (!sides) {
    sides = { home: { ...NO_STATS }, away: { ...NO_STATS } };
    for (const { key, home, away } of match.stats) {
      const name = STAT_NAMES.get(key);
      if (!name) continue;
      sides.home[name] = num(home);
      sides.away[name] = num(away);
    }
    matchStats.set(match, sides);
  }
  return sides;
}

export function finishedClubMatches(matches, clubId, leagueId) {
  return matches
    .filter(
      (m) =>
        m.status === "finished" &&
        (m.home?.id === clubId || m.away?.id === clubId) &&
        (!leagueId ||
          (leagueId instanceof Set
            ? leagueId.has(m.leagueId)
            : m.leagueId === leagueId)) &&
        Number.isInteger(m.home.score) &&
        Number.isInteger(m.away.score),
    )
    .sort((a, b) =>
      String(a.timeUtc || a.date).localeCompare(String(b.timeUtc || b.date)),
    );
}

/** One row a finished match of a club: its score, and both sides' statistics by name (EUROPE_STATS). */
export function teamRows(matches, clubId, leagueId) {
  return finishedClubMatches(matches, clubId, leagueId).map((m) => {
    const side = m.home.id === clubId ? "home" : "away";
    const other = side === "home" ? "away" : "home";
    const stats =
      m.coverage?.teamStatsReliable !== false && m.stats?.length
        ? statsOf(m)
        : null;
    const gf = m[side].score;
    const ga = m[other].score;
    const ownStats = stats ? stats[side] : null;
    const oppStats = stats ? stats[other] : null;
    return {
      match: m,
      side,
      opponent: m[other],
      gf,
      ga,
      result: gf > ga ? "V" : gf === ga ? "N" : "D",
      points: gf > ga ? 3 : gf === ga ? 1 : 0,
      own: ownStats,
      opp: oppStats,
      xpts: matchChances(m, side, ownStats?.xg, oppStats?.xg)?.xpts ?? null,
    };
  });
}

/**
 * Actual and expected points on the same matches, those whose xPts is known; the xG for and
 * against on the matches that know both (VI-23 B6, finding 9 and N5). Unknown without such a
 * match. A consumer reads these, not record.points − xptsTotal nor values.xg − values.xga, whose
 * terms stand on different matches.
 */
export function pairedFields(rows) {
  const points = rows.filter((row) => finite(row.xpts));
  const xg = rows.filter((row) => finite(row.own?.xg) && finite(row.opp?.xg));
  const actual = points.reduce((t, row) => t + row.points, 0);
  const expected = points.reduce((t, row) => t + row.xpts, 0);
  const xgFor = xg.reduce((t, row) => t + row.own.xg, 0);
  const xgAgainst = xg.reduce((t, row) => t + row.opp.xg, 0);
  const delta = xg.reduce((t, row) => t + (row.own.xg - row.opp.xg), 0);
  return {
    pairedMatches: points.length,
    pairedActualPoints: points.length ? actual : null,
    pairedExpectedPoints: points.length ? expected : null,
    pairedPointsDelta: points.length ? actual - expected : null,
    pairedXgMatches: xg.length,
    pairedXgFor: xg.length ? xgFor : null,
    pairedXgAgainst: xg.length ? xgAgainst : null,
    pairedXgDelta: xg.length ? delta : null,
    pairedXgDeltaPerMatch: xg.length ? delta / xg.length : null,
  };
}

export function recordOf(rows) {
  const r = { matches: rows.length, w: 0, d: 0, l: 0, gf: 0, ga: 0, points: 0 };
  for (const row of rows) {
    r[row.result === "V" ? "w" : row.result === "N" ? "d" : "l"]++;
    r.gf += row.gf;
    r.ga += row.ga;
    r.points += row.points;
  }
  return r;
}

export function valuesOf(rows) {
  return Object.fromEntries(
    Object.entries(POOL_METRICS).map(([key, metric]) => [
      key,
      metric.get(rows),
    ]),
  );
}

export function coverageOf(rows) {
  return Object.fromEntries(
    Object.entries(POOL_METRICS).map(([key, metric]) => [
      key,
      metric.count(rows),
    ]),
  );
}

/**
 * Positions, centiles, ranks and Agonetic indices of a pool of clubs. One league
 * ranks on totals; a mixed pool (several leagues, or a club from another
 * league) ranks per match, since clubs have not played the same games.
 */
export function rankCohort(clubs, { perMatch = false } = {}) {
  const per = (club, value) =>
    perMatch ? value / (club.record.matches || 1) : value;
  clubs.sort(
    (a, b) =>
      per(b, b.record.points) - per(a, a.record.points) ||
      per(b, b.record.gf - b.record.ga) - per(a, a.record.gf - a.record.ga) ||
      per(b, b.record.gf) - per(a, a.record.gf) ||
      a.name.localeCompare(b.name, "fr"),
  );
  clubs.forEach((club, i) => (club.position = i + 1));
  rankExpectedPoints(clubs, perMatch);
  const distributions = Object.fromEntries(
    Object.keys(POOL_METRICS).map((key) => [
      key,
      clubs.map((club) => club.values[key]).filter((v) => v != null),
    ]),
  );
  const scarce = (key) =>
    (SHOT_METRICS.includes(key) || PHYSICAL_METRICS.includes(key)) &&
    distributions[key].length < MIN_MEASURED;
  for (const club of clubs) {
    club.centiles = Object.fromEntries(
      Object.entries(POOL_METRICS).map(([key, metric]) => [
        key,
        centile(distributions[key], club.values[key], metric.better || 1),
      ]),
    );
    club.ranks = Object.fromEntries(
      Object.entries(POOL_METRICS).map(([key, metric]) => {
        const v = club.values[key];
        if (v == null || scarce(key)) return [key, null];
        const better = metric.better === -1 ? (x) => x < v : (x) => x > v;
        return [key, 1 + distributions[key].filter(better).length];
      }),
    );
    club.phases = Object.fromEntries(
      POOL_PHASES.map((phase) => {
        const vals = phase.keys
          .map((k) => club.centiles[k])
          .filter((v) => v != null);
        return [
          phase.key,
          vals.length
            ? Math.round(vals.reduce((a, b) => a + b, 0) / vals.length)
            : null,
        ];
      }),
    );
    const weights = {
      attack: 0.3,
      defence: 0.3,
      control: 0.15,
      pressing: 0.1,
      setpieces: 0.05,
      finishing: 0.1,
    };
    let total = 0;
    let weight = 0;
    for (const [k, w] of Object.entries(weights))
      if (club.phases[k] != null) {
        total += club.phases[k] * w;
        weight += w;
      }
    club.vegaIndex = weight ? Math.round(total / weight) : null;
  }
  const stats = Object.fromEntries(
    Object.keys(POOL_METRICS).map((key) => {
      const sorted = scarce(key)
        ? []
        : [...distributions[key]].sort((a, b) => a - b);
      return [
        key,
        {
          median: median(sorted),
          dist: [0.1, 0.25, 0.5, 0.75, 0.9].map((q) => quantile(sorted, q)),
          min: sorted[0],
          max: sorted[sorted.length - 1],
        },
      ];
    }),
  );
  [...clubs]
    .sort((a, b) => (b.vegaIndex ?? -1) - (a.vegaIndex ?? -1))
    .forEach((club, i) => (club.vegaRank = i + 1));
  return { clubs, stats };
}

function summarizeRows(rows, { includeMetrics = true } = {}) {
  const rec = recordOf(rows);
  const paired = pairedFields(rows);
  return {
    played: rec.matches,
    w: rec.w,
    d: rec.d,
    l: rec.l,
    gf: rec.gf,
    ga: rec.ga,
    points: rec.points,
    cleanSheetsCount: rows.filter((row) => row.ga === 0).length,
    xptsTotal: paired.pairedExpectedPoints ?? 0,
    ...paired,
    ...(includeMetrics
      ? {
          values: valuesOf(rows),
          coverage: coverageOf(rows),
          matchIds: rows.map((row) => row.match.id),
        }
      : {}),
  };
}

/**
 * Server-side aggregator for GET /api/clubs/europe/summary: turns the Top 7 + UEFA finished
 * collected matches into compact per-club domestic & European summaries with exact parity.
 */
export function summarizeEuropeMatches({
  season,
  generation = null,
  builtAt = null,
  level = {
    kind: "elo",
    label: "Elo du classement de puissance",
    scope: "clubs",
  },
  leagues = [],
  uefa = [],
  clubs = [],
  levels = {},
  women = [],
  matches = [],
}) {
  const byClub = new Map();
  for (const m of matches) {
    for (const id of [m.home?.id, m.away?.id]) {
      if (!id) continue;
      let list = byClub.get(id);
      if (!list) {
        list = [];
        byClub.set(id, list);
      }
      list.push(m);
    }
  }
  const uefaIds = uefa.map((c) => c.id);
  const summarizedClubs = clubs.map((club) => {
    const clubMatches = byClub.get(club.id) || [];
    const eurScope = new Set([club.leagueId, ...uefaIds]);
    const eurRows = teamRows(clubMatches, club.id, eurScope);
    // The league's rows are among them, in the same order: expected points are worked out once.
    const domRows = eurRows.filter(
      (row) => row.match.leagueId === club.leagueId,
    );
    return {
      ...club,
      domestic: summarizeRows(domRows, { includeMetrics: false }),
      european: summarizeRows(eurRows, { includeMetrics: true }),
    };
  });
  return {
    season,
    ...(generation != null ? { generation } : {}),
    builtAt,
    level,
    leagues,
    uefa,
    clubs: summarizedClubs,
    levels,
    women,
  };
}

function cohortMember(member, league, agg) {
  return {
    id: member.id,
    name: member.name,
    imageUrl: member.imageUrl,
    country: member.country,
    league,
    rows: [],
    matchIds: agg.matchIds || [],
    cleanSheetsCount: agg.cleanSheetsCount ?? 0,
    record: {
      matches: agg.played,
      w: agg.w,
      d: agg.d,
      l: agg.l,
      gf: agg.gf,
      ga: agg.ga,
      points: agg.points,
    },
    xptsTotal: agg.xptsTotal,
    pairedMatches: agg.pairedMatches,
    pairedActualPoints: agg.pairedActualPoints,
    pairedExpectedPoints: agg.pairedExpectedPoints,
    pairedPointsDelta: agg.pairedPointsDelta,
    pairedXgMatches: agg.pairedXgMatches,
    pairedXgFor: agg.pairedXgFor,
    pairedXgAgainst: agg.pairedXgAgainst,
    pairedXgDelta: agg.pairedXgDelta,
    pairedXgDeltaPerMatch: agg.pairedXgDeltaPerMatch,
    values: { ...(agg.values || {}) },
    coverage: { ...(agg.coverage || {}) },
  };
}

/**
 * Client-side pool builder from GET /api/clubs/europe/summary: strength map, leaguePosition,
 * leagueXptsPosition, club cohorts, levels.
 */
export function buildEuropePoolFromSummary(summary) {
  const strength = new Map();
  const clubs = [];
  for (const league of summary.leagues || []) {
    const members = (summary.clubs || []).filter(
      (c) => c.leagueId === league.id,
    );
    const domCohort = rankCohort(
      members
        .filter((m) => (m.domestic?.played || 0) > 0)
        .map((m) => cohortMember(m, league, m.domestic)),
    );
    const memberById = new Map(members.map((m) => [m.id, m]));
    for (const club of domCohort.clubs) {
      const member = memberById.get(club.id);
      strength.set(club.id, {
        score: member?.level ?? null,
        coefficient: member?.uefaCoefficient ?? null,
        position: club.position,
        xptsPosition: club.xptsPosition,
        league,
      });
    }
    const eurCohort = rankCohort(
      members
        .filter((m) => (m.european?.played || 0) > 0)
        .map((m) => cohortMember(m, league, m.european)),
    );
    for (const club of eurCohort.clubs) {
      const s = strength.get(club.id);
      club.strength = s?.score ?? null;
      club.leaguePosition = s?.position ?? null;
      club.leagueXptsPosition = s?.xptsPosition ?? null;
      club.coefficient = s?.coefficient ?? null;
    }
    clubs.push(...eurCohort.clubs);
  }
  return {
    season: summary.season,
    builtAt: summary.builtAt,
    clubs,
    strength,
    levels: new Map(Object.entries(summary.levels || {})),
    women: new Set(summary.women || []),
  };
}
