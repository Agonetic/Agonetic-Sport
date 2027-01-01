import { isNumber } from "./format.js";
import { competitionKickoff, fixtureDay, parisDay } from "./fixtures.js";
import { placeOf } from "./match-clock.js";
import { clubMatchIndex } from "./club-competitions.js";
import { aggregateSeasonPlayers } from "./season-player.js";

export { clubMatchIndex, normalizedFixture } from "./club-competitions.js";

export const CLUB_METRICS = {
  pointsPerMatch: { label: "Points / match", result: true },
  goalsFor: { label: "Buts marqués / match", result: true },
  goalsAgainst: {
    label: "Buts encaissés / match",
    result: true,
    lowerIsBetter: true,
  },
  xgFor: { label: "xG pour / match" },
  xgAgainst: { label: "xG contre / match", lowerIsBetter: true },
  xgDifference: { label: "Différence xG / match" },
  shotsFor: { label: "Tirs pour / match" },
  shotsAgainst: { label: "Tirs contre / match", lowerIsBetter: true },
  shotsOnTarget: { label: "Tirs cadrés / match" },
  possession: { label: "Possession", unit: "%" },
  passes: { label: "Passes tentées / match" },
  passesAccurate: { label: "Passes réussies / match" },
  touchesBox: { label: "Ballons dans la surface / match" },
  corners: { label: "Corners / match" },
  duelsWon: { label: "Duels gagnés / match" },
  aerialsWon: { label: "Duels aériens gagnés / match" },
  tackles: { label: "Tacles / match" },
  interceptions: { label: "Interceptions / match" },
  clearances: { label: "Dégagements / match" },
  saves: { label: "Arrêts / match" },
};
const STAT_KEYS = {
  xgFor: ["expected_goals", "xg"],
  shotsFor: ["total_shots", "shots"],
  shotsOnTarget: ["ShotsOnTarget", "shotsOnTarget"],
  possession: ["BallPossesion", "possession"],
  passes: ["passes"],
  passesAccurate: ["accurate_passes"],
  touchesBox: ["touches_opp_box"],
  corners: ["corners"],
  duelsWon: ["duel_won"],
  aerialsWon: ["aerials_won"],
  tackles: ["matchstats.headers.tackles"],
  interceptions: ["interceptions"],
  clearances: ["clearances"],
  saves: ["keeper_saves"],
};
const kickoff = (match) =>
  Date.parse(match.timeUtc || match.time_utc || "") || null;
export function beforeMatch(candidate, reference) {
  const a = kickoff(candidate),
    b = kickoff(reference);
  return a && b
    ? a < b
    : Boolean(
        candidate.date && reference.date && candidate.date < reference.date,
      );
}
const newRecord = () => ({
  matches: 0,
  wins: 0,
  draws: 0,
  losses: 0,
  points: 0,
  goalsFor: 0,
  goalsAgainst: 0,
  cleanSheets: 0,
});
function addResult(record, own, against) {
  record.matches++;
  record.goalsFor += own;
  record.goalsAgainst += against;
  if (against === 0) record.cleanSheets++;
  if (own > against) {
    record.wins++;
    record.points += 3;
  } else if (own === against) {
    record.draws++;
    record.points++;
  } else record.losses++;
}
function observedStat(match, side, key, field) {
  const row = match.stats?.find((stat) => stat.key === key);
  const value = row?.[side] ?? (field ? match[side]?.[field] : null);
  return isNumber(value) ? value : null;
}
function addStat(stats, key, value) {
  if (!isNumber(value)) return;
  const stat = (stats[key] ||= { sum: 0, count: 0 });
  stat.sum += value;
  stat.count++;
}
// The quarter of an hour of a goal, the first half's stoppage in its last and extra time in the match's; null in the shoot-out.
function quarterOf(shot) {
  const range = { first: [0, 2], second: [3, 5], extra: [5, 5] }[placeOf(shot)];
  if (!range || !isNumber(shot.minute)) return null;
  const quarter = Math.floor((shot.minute - 0.01) / 15);
  return Math.min(range[1], Math.max(range[0], quarter));
}
export function clubSummary(
  data,
  clubId,
  { competition = "all", before = null } = {},
) {
  const games = (clubMatchIndex(data).byClub.get(clubId) || []).filter(
    (m) =>
      (competition === "all" || m.leagueId === competition) &&
      (!before || beforeMatch(m, before)),
  );
  const record = newRecord(),
    home = newRecord(),
    away = newRecord(),
    stats = {},
    forms = [],
    formations = new Map();
  let excludedStats = 0,
    unscored = 0;
  const identity =
    games[0] && (games[0].home.id === clubId ? games[0].home : games[0].away);
  const times = {
    for: Array(6).fill(0),
    against: Array(6).fill(0),
    observed: 0,
  };
  const shots = [];
  for (const match of games) {
    if (match.status !== "finished") continue;
    const side = match.home.id === clubId ? "home" : "away",
      opponent = side === "home" ? "away" : "home";
    const own = match[side].score,
      other = match[opponent].score;
    if (!(
      Number.isInteger(own) &&
      own >= 0 &&
      Number.isInteger(other) &&
      other >= 0
    )) {
      unscored++;
      continue;
    }
    addResult(record, own, other);
    addResult(side === "home" ? home : away, own, other);
    forms.push({
      match,
      result: own > other ? "V" : own === other ? "N" : "D",
      scoreFor: own,
      scoreAgainst: other,
      side,
    });
    const formation = match[side].formation;
    if (formation)
      formations.set(formation, (formations.get(formation) || 0) + 1);
    if (match.coverage?.teamStatsReliable === false) excludedStats++;
    else {
      for (const [name, [key, field]] of Object.entries(STAT_KEYS))
        addStat(stats, name, observedStat(match, side, key, field));
      const xgFor = observedStat(match, side, "expected_goals", "xg"),
        xgAgainst = observedStat(match, opponent, "expected_goals", "xg");
      addStat(stats, "xgAgainst", xgAgainst);
      addStat(
        stats,
        "shotsAgainst",
        observedStat(match, opponent, "total_shots", "shots"),
      );
      if (isNumber(xgFor) && isNumber(xgAgainst))
        addStat(stats, "xgDifference", xgFor - xgAgainst);
    }
    for (const shot of match.shots || []) {
      if (![clubId, match[opponent].id].includes(shot.teamId)) continue;
      shots.push({
        ...shot,
        matchId: match.id,
        date: match.date,
        season: match.season,
        leagueId: match.leagueId,
        forClub: shot.teamId === clubId,
      });
      const quarter = quarterOf(shot);
      if (shot.isGoal && !shot.isOwnGoal && quarter != null) {
        times[shot.teamId === clubId ? "for" : "against"][quarter]++;
        times.observed++;
      }
    }
  }
  forms.sort((a, b) =>
    String(b.match.timeUtc || b.match.date).localeCompare(
      String(a.match.timeUtc || a.match.date),
    ),
  );
  return {
    id: clubId,
    name:
      identity?.name ||
      data.teams?.find((t) => t.id === clubId)?.name ||
      "Club",
    imageUrl: identity?.imageUrl,
    ...record,
    home,
    away,
    stats,
    forms,
    games,
    formations: [...formations].sort((a, b) => b[1] - a[1]),
    excludedStats,
    unscored,
    shots,
    goalTimes: times,
  };
}
export function clubMetric(club, key) {
  if (!club?.matches) return { value: null, count: 0 };
  if (CLUB_METRICS[key]?.result)
    return {
      value:
        key === "pointsPerMatch"
          ? club.points / club.matches
          : club[key] / club.matches,
      count: club.matches,
    };
  const stat = club.stats[key];
  return {
    value: stat?.count ? stat.sum / stat.count : null,
    count: stat?.count || 0,
  };
}
export function clubSquad(data, club, options = {}) {
  const games = club.games.filter((m) => m.status === "finished");
  const valid = new Set(games.map((m) => m.id));
  const extra = new Set(
    games
      .filter((m) => m.extraTime === true || m.scoreEt != null)
      .map((m) => m.id),
  );
  const rows = data.appearances.filter(
    (row) => row.teamId === club.id && valid.has(row.matchId),
  );
  const scores = data.playerScores || {};
  const profiles = aggregateSeasonPlayers(rows)
    .map((p) => {
      const s = Number(scores[p.id]);
      return {
        ...p,
        score: scores[p.id] != null && Number.isFinite(s) ? s : null,
      };
    })
    .sort(
      (a, b) => b.minutes - a.minutes || a.name.localeCompare(b.name, "fr"),
    );
  const lineups = new Map();
  for (const row of rows) {
    if (isNumber(row.minutes) && row.minutes > 90 && row.minutes <= 120)
      extra.add(row.matchId);
    if (row.starter === true) {
      if (!lineups.has(row.matchId)) lineups.set(row.matchId, new Set());
      lineups.get(row.matchId).add(row.playerId);
    }
  }
  const known = club.forms
    .slice()
    .reverse()
    .flatMap((form) =>
      lineups.get(form.match.id)?.size === 11
        ? [lineups.get(form.match.id)]
        : [],
    );
  let continuity = 0;
  for (let i = 1; i < known.length; i++)
    continuity += [...known[i]].filter((id) => known[i - 1].has(id)).length;
  const totalMinutes = profiles.reduce((sum, p) => sum + p.minutes, 0);
  return {
    profiles,
    used: profiles.filter((p) => p.matches > 0).length,
    totalMinutes,
    possibleMinutes: valid.size * 90 + extra.size * 30,
    lineupMatches: known.length,
    transitions: Math.max(0, known.length - 1),
    continuity: known.length > 1 ? continuity / (known.length - 1) : null,
    topElevenMinuteShare: totalMinutes
      ? (profiles.slice(0, 11).reduce((sum, p) => sum + p.minutes, 0) /
          totalMinutes) *
        100
      : null,
  };
}

export function upcomingClubMatches(club, now = Date.now(), limit = 3) {
  return club.games
    .filter(
      (m) =>
        m.status === "not_started" ||
        m.status === "in_play" ||
        m.status === "suspended",
    )
    .filter((m) => {
      if (m.status === "in_play" || m.status === "suspended") return true;
      const time = competitionKickoff(m);
      if (time !== null) return time >= now - 4.5 * 3600000;
      const day = fixtureDay(m);
      return !day || day >= parisDay(now);
    })
    .sort((a, b) =>
      String(a.timeUtc || a.date).localeCompare(String(b.timeUtc || b.date)),
    )
    .slice(0, limit);
}
/**
 * What a club's season holds: the finished games the base knows by their result,
 * and how many of them were read with their statistics (`rows`, what every
 * indicator of the profile is computed from). A season known only by its
 * results has nothing to rank.
 */
export function seasonCoverage(club, rows) {
  const played = club.games.filter((m) => m.status === "finished").length;
  return { played, analysed: rows.length, empty: rows.length === 0 };
}
/** Results by formation: only matches whose formation the source gives. */
export function formationRecords(club) {
  const records = new Map();
  for (const form of club.forms) {
    const formation = form.match[form.side]?.formation;
    if (!formation) continue;
    const record = records.get(formation) || {
      formation,
      matches: 0,
      wins: 0,
      draws: 0,
      losses: 0,
      goalsFor: 0,
      goalsAgainst: 0,
    };
    record.matches++;
    record.goalsFor += form.scoreFor;
    record.goalsAgainst += form.scoreAgainst;
    if (form.result === "V") record.wins++;
    else if (form.result === "N") record.draws++;
    else record.losses++;
    records.set(formation, record);
  }
  return [...records.values()].sort((a, b) => b.matches - a.matches);
}
