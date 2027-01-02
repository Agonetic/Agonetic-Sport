/**
 * Pre-game tactical & contextual insights client service.
 *
 * Fetches GET /api/matches/{id}/preview via the shared resource cache (degrading cleanly to null
 * when unavailable) and exposes pure computation helpers shared by MatchPreview, MatchupTactique,
 * MatchKeyPlayers, and MatchStyleSection.
 */
import { optionalData } from "./resource-cache.js";
import { json } from "./resources.js";
import { useHalves } from "../hooks/useHalves.js";
import { publicInsights } from "./public-half.js";
import { clubSquad } from "./club-analysis.js";
import { formMatches, SEASON_MINUTES } from "./match-preview.js";
import { isNumber } from "./format.js";
import { gradeOf, matchGrade10 } from "./grades.js";

export const MATCHUP_SLOTS = [
  "LW",
  "CF",
  "RW",
  "CAM",
  "CDM",
  "CM",
  "LB",
  "CB",
  "RB",
];
export const MATCHUP_LANES = [
  { key: "left", x: 86, slots: ["LW", "CAM", "LB"] },
  { key: "centre", x: 230, slots: ["CF", "CDM", "CB"] },
  { key: "right", x: 374, slots: ["RW", "CM", "RB"] },
];
const ROW_WEIGHTS = [0.5, 0.3, 0.2];

/** Fetch /api/matches/{id}/preview; returns { loading, value } where value degrades to null on error/404. */
export function useMatchPreviewInsights(matchId, enabled = true) {
  const on = Boolean(enabled && matchId);
  const resource = useHalves(
    "matchStyle",
    (depth) => [
      `preview-insights:${matchId || "none"}${depth && ":" + depth}`,
      ({ signal } = {}) =>
        json(
          `/api/matches/${encodeURIComponent(matchId)}/preview${depth && `?depth=${depth}`}`,
          { signal },
        )
          .then((body) => body?.data ?? null)
          .catch(optionalData),
    ],
    publicInsights,
    on,
  );
  if (!on) return { loading: false, value: null };
  return {
    loading: Boolean(resource.loading && resource.value === undefined),
    value: resource.value ?? null,
  };
}

/**
 * The expected ranks, or null when they count more clubs than the table on show: the Champions League's count those
 * of its qualifying rounds (81 for a table of 36), and a conference's the whole league, so the two cannot be compared.
 */
export function expectedRanks(xpos, clubs) {
  const size = Math.max(
    xpos?.home?.leagueSize ?? 0,
    xpos?.away?.leagueSize ?? 0,
    Object.keys(xpos?.byTeam || {}).length,
  );
  return size && size <= clubs ? xpos : null;
}

/** Restrict both totals to matches with xG inside the latest six. */
export function lastSixSummary(club) {
  const rows = formMatches(club, 6);
  if (rows.length < 3) return null;
  const covered = rows.filter((r) => isNumber(r.xgFor));
  const hasXg = covered.length >= Math.min(4, rows.length);
  const goals = (hasXg ? covered : rows).reduce(
    (sum, r) => sum + (isNumber(r.scoreFor) ? r.scoreFor : 0),
    0,
  );
  const xg = covered.reduce((sum, r) => sum + r.xgFor, 0);
  return {
    matches: rows.length,
    covered: covered.length,
    goals,
    xg: hasXg ? Number(xg.toFixed(1)) : null,
    delta: hasXg ? Number((goals - xg).toFixed(1)) : null,
  };
}

/** Find top absent star players (by Score Agonetic or grade, >= 300 mins) across both clubs. */
export function topAbsentStars(clubs, absents, limit = 2) {
  if (!clubs?.value || !absents) return [];
  const found = [];
  for (const side of ["home", "away"]) {
    const rows = absents[side]?.view?.rows || [];
    if (!rows.length || !clubs[side]) continue;
    const profiles = new Map(
      clubSquad(clubs.value.data, clubs[side]).profiles.map((p) => [p.id, p]),
    );
    for (const a of rows) {
      const p = profiles.get(a.player.id);
      if (!p || !(p.minutes >= SEASON_MINUTES)) continue;
      const rankScore = isNumber(p.score)
        ? p.score
        : isNumber(p.grade)
          ? p.grade
          : -1;
      if (rankScore < 0 || found.some((star) => star.profile.id === p.id))
        continue;
      found.push({
        side,
        name: a.player.name,
        rankScore,
        profile: p,
        absence: a,
      });
    }
  }
  return found.sort((a, b) => b.rankScore - a.rankScore).slice(0, limit);
}

/** Build structured verdict metadata for the Model Verdict & Projected xG bento hero. */
export function verdictSummary(reading, homeName, awayName, clubs, absents) {
  if (!reading?.forecast) return null;
  const f = reading.forecast;
  const maxWin = Math.max(f.home, f.away);
  const gap = Math.abs(f.home - f.away);
  const confidence =
    maxWin >= 0.62 && gap >= 0.24
      ? "high"
      : maxWin >= 0.45 && gap >= 0.1
        ? "medium"
        : "low";
  const favSide = f.home >= f.away ? "home" : "away";
  const verdictKey =
    gap < 0.06 ? "even" : `${favSide}${f[favSide] >= 0.62 ? "Strong" : "Edge"}`;
  const missingStars = topAbsentStars(clubs, absents, 2);
  // A prior meeting is present in both clubs' season records.
  const homeGames = new Set(clubs?.home?.forms?.map(({ match }) => match.id));
  const shared = clubs?.away?.forms?.filter(
    ({ match }) => match.id != null && homeGames.has(match.id),
  );
  const sampleMatches =
    (clubs?.home?.matches || 0) +
    (clubs?.away?.matches || 0) -
    (shared?.length || 0);
  return {
    confidence,
    verdictKey,
    favName: favSide === "home" ? homeName : awayName,
    missingStars,
    sampleMatches,
  };
}

/** Compute the unified Matchup Tactique model for one direction ('home'|'away') and metric ('gi'|'xg'|'xt'). */
export function computeMatchupModel(matchup, dir = "home", metric = "gi") {
  if (!matchup?.attacking || !matchup?.defensive) return null;
  const attSide = dir === "away" ? "away" : "home";
  const defSide = attSide === "home" ? "away" : "home";
  const att = matchup.attacking[attSide];
  const def = matchup.defensive[defSide];
  const oppDef = matchup.defensive[attSide];
  if (!att || !def) return null;

  const activeMetric = matchup.availableMetrics?.includes(metric)
    ? metric
    : matchup.availableMetrics?.[0] || "gi";
  const defMap = def[activeMetric];
  const oppDefMap = oppDef?.[activeMetric] || defMap;
  if (!defMap) return null;

  const value = (map, slot) => (isNumber(map[slot]) ? map[slot] : 0);
  const values = Object.fromEntries(
    MATCHUP_SLOTS.map((slot) => [slot, value(defMap, slot)]),
  );
  const max = Math.max(0, ...Object.values(values));
  const globalMax = Math.max(
    max,
    ...MATCHUP_SLOTS.map((slot) => value(oppDefMap, slot)),
  );
  const shares = MATCHUP_LANES.map((lane) => att.channels[lane.key].share);
  const maxShare = Math.max(1, ...shares);

  const lanes = MATCHUP_LANES.map((lane, index) => {
    const ch = att.channels[lane.key];
    const weighted = lane.slots.reduce(
      (acc, slot, j) => acc + values[slot] * ROW_WEIGHTS[j],
      0,
    );
    const vuln = globalMax > 0 ? weighted / globalMax : 0;
    const status = vuln >= 0.55 ? "open" : vuln < 0.3 ? "lock" : "mid";
    const underused = status === "open" && ch.share < 25;
    return {
      ...lane,
      index,
      share: ch.share,
      actions: ch.actions,
      vuln,
      status,
      underused,
    };
  });

  const classify = (v) =>
    max > 0 && v > 0 && v >= 0.55 * max
      ? "hot"
      : max === 0 || v <= 0.12 * max
        ? "lock"
        : "mod";
  const top3 = MATCHUP_SLOTS.map((slot, i) => ({
    slot,
    value: values[slot],
    laneKey: MATCHUP_LANES.find((l) => l.slots.includes(slot))?.key || "centre",
    index: i,
  }))
    .filter((entry) => entry.value > 0)
    .sort((a, b) => b.value - a.value || a.index - b.index)
    .slice(0, 3);

  const primaryLane = lanes.reduce(
    (best, l) => (l.share > best.share ? l : best),
    lanes[0],
  );
  const aligned = top3[0]?.laneKey === primaryLane.key;

  return {
    attSide,
    defSide,
    metric: activeMetric,
    att,
    def,
    values,
    max,
    globalMax,
    maxShare,
    lanes,
    classify,
    top3,
    primaryLane,
    aligned,
  };
}

const rowGrade = (row) =>
  isNumber(row?.grade)
    ? row.grade
    : isNumber(row?.gradeZ)
      ? gradeOf(row.gradeZ)
      : null;

/**
 * Assemble the enriched Key Players rows for both clubs, merging season Score Agonetic (/100),
 * last-5 match grades (/10) sparkline, xGI/90, Mins %, and API insights (toScore %, assist %,
 * rotation risk, historical vsOpponent xGI/90).
 */
export function keyPlayerRows(match, clubs, absents, insights) {
  if (!clubs?.value) return [];
  const data = clubs.value.data;
  const apiPlayers = insights?.players || {};
  const lookupApi = (side, id) =>
    apiPlayers[`${side}:${id}`] ||
    (apiPlayers[id]?.side === side ? apiPlayers[id] : null);
  const absentMap = new Map();
  for (const side of ["home", "away"]) {
    for (const a of absents?.[side]?.view?.rows || []) {
      absentMap.set(`${side}:${a.player.id}`, a);
    }
  }

  // Last 5 finished match IDs per club (oldest -> newest) for aligned 5-bar sparklines
  const last5IdsBySide = {
    home: (clubs.home?.forms || [])
      .slice(0, 5)
      .reverse()
      .map((f) => f.match.id),
    away: (clubs.away?.forms || [])
      .slice(0, 5)
      .reverse()
      .map((f) => f.match.id),
  };

  // Index per-match appearance grades by (teamId, playerId, matchId)
  const appGrade = new Map();
  for (const row of data?.appearances || []) {
    const g = rowGrade(row);
    if (g == null) continue;
    appGrade.set(
      `${row.teamId}:${row.playerId}:${row.matchId}`,
      matchGrade10(g),
    );
  }

  const rows = [];
  for (const side of ["home", "away"]) {
    const club = clubs[side];
    if (!club) continue;
    const squad = clubSquad(data, club).profiles || [];
    const teamMatches = club.matches || 0;
    const last5Ids = last5IdsBySide[side];

    // Club rank by Score Agonetic (/100) among active (non-departed) squad members
    const ranked = [...squad]
      .filter(
        (p) =>
          !lookupApi(side, p.id)?.departed &&
          p.minutes >= SEASON_MINUTES &&
          isNumber(p.score),
      )
      .sort((a, b) => b.score - a.score);
    const rankById = new Map(ranked.map((p, i) => [p.id, i + 1]));

    for (const p of squad) {
      if (!(p.minutes > 0)) continue;
      const api = lookupApi(side, p.id);
      if (api?.departed) continue;
      const absence = absentMap.get(`${side}:${p.id}`) || null;
      const absent = Boolean(absence) || api?.probableRole === "absent";
      const last5 = last5Ids.map(
        (mid) => appGrade.get(`${club.id}:${p.id}:${mid}`) ?? null,
      );

      const xgStat = p.stats?.xg;
      const xaStat = p.stats?.xa;
      const fallbackXgi90 =
        xgStat &&
        xaStat &&
        isNumber(xgStat.sum) &&
        isNumber(xaStat.sum) &&
        xgStat.minutes >= 90 &&
        xaStat.minutes >= 90
          ? Number(
              (
                (xgStat.sum * 90) / xgStat.minutes +
                (xaStat.sum * 90) / xaStat.minutes
              ).toFixed(2),
            )
          : null;
      const xgiPer90 = isNumber(api?.xgiPer90) ? api.xgiPer90 : fallbackXgi90;
      const minsPct = isNumber(api?.minsPct)
        ? api.minsPct
        : teamMatches > 0
          ? Math.min(100, Math.round((p.minutes / (teamMatches * 90)) * 100))
          : null;

      const toScorePct = absent
        ? null
        : isNumber(api?.toScorePct)
          ? api.toScorePct
          : null;
      const assistPct = absent
        ? null
        : isNumber(api?.assistPct)
          ? api.assistPct
          : null;
      const rotation = absent ? null : api?.rotation || null;
      const vsOpponent = api?.vsOpponent || null;
      const positionLabel =
        typeof p.position === "string"
          ? p.position
          : typeof p.role === "string"
            ? p.role
            : typeof p.role?.label === "string"
              ? p.role.label
              : null;

      rows.push({
        id: p.id,
        name: p.name,
        imageUrl: p.imageUrl,
        position: positionLabel,
        side,
        teamName: match[side]?.name || "",
        score: isNumber(p.score) ? p.score : null,
        rank: rankById.get(p.id) ?? null,
        minutes: p.minutes,
        last5,
        toScorePct,
        assistPct,
        xgiPer90,
        minsPct: absent ? null : minsPct,
        rotation,
        vsOpponent,
        absent,
      });
    }
  }

  return rows.sort((a, b) => {
    // Active attacking/high-impact contributors first, absent high-profile players still reachable
    if (a.absent !== b.absent) return a.absent ? 1 : -1;
    const scA = a.toScorePct ?? -1;
    const scB = b.toScorePct ?? -1;
    if (scA !== scB) return scB - scA;
    const sA = a.score ?? -1;
    const sB = b.score ?? -1;
    if (sA !== sB) return sB - sA;
    const xA = a.xgiPer90 ?? -1;
    const xB = b.xgiPer90 ?? -1;
    if (xA !== xB) return xB - xA;
    return (b.minutes || 0) - (a.minutes || 0);
  });
}
