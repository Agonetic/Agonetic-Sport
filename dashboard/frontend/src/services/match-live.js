/**
 * The live view of a match (components/MatchLive.jsx): what the feed's state
 * (GET /live/matches/{id}, hooks/useLiveMatch.js) says, put in the order and the words the
 * page shows. Pure: the state in, rows out.
 */

import {
  byClock,
  halfOf,
  minuteOf,
  placeOf,
  restartChange,
} from "./match-clock.js";

export const LIVE_PERIODS = {
  first_half: "1re mi-temps",
  second_half: "2e mi-temps",
  extra_time: "Prolongation",
  penalties: "Tirs au but",
};
const GOALS = new Set(["goal", "own_goal", "penalty_goal"]);
const EVENT_LABELS = {
  goal: "But",
  own_goal: "But contre son camp",
  penalty_goal: "But sur penalty",
  missed_penalty: "Penalty manqué",
  yellow_card: "Carton jaune",
  red_card: "Carton rouge",
  substitution: "Remplacement",
  var: "Décision vidéo",
};

const PLACEHOLDER_PLAYER_RE =
  /^(?:t\.?b\.?[dca]\.?|to\s+be\s+(?:decided|confirmed|announced)|unknown(?:\s+player)?|(?:player|scorer)\s+t\.?b\.?[dca]\.?|inconnu|joueur\s+inconnu|n\/a|none|null|[-–—?.\s]+)$/i;

/** Drop provider placeholder strings (e.g. "TBD", "TBC", "Unknown") so unnamed goals never show a fake scorer. */
export function cleanLivePlayerName(value) {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  return !trimmed || PLACEHOLDER_PLAYER_RE.test(trimmed) ? null : trimmed;
}

export const STALE_FEED_MS = 180_000;

export const liveMinute = (minute, added, period) => {
  if (!Number.isInteger(minute) || minute < 0) return "—";
  const minuteAdded = Number.isInteger(added) && added > 0 ? added : null;
  return `${minuteOf({ minute, minuteAdded, period })}’`;
};

/** True when an in_play feed has not received any fresh observation for > 180 s (PL-73 / P2-13). */
export function isFeedStale(live, nowMs) {
  if (!live || live.status !== "in_play" || !Number.isFinite(nowMs))
    return false;
  const fresh = Date.parse(live.freshAt || live.updatedAt || "");
  return Number.isFinite(fresh) && nowMs - fresh > STALE_FEED_MS;
}

/** Smooth monotonic "Anchor + Tick" live clock clamped to period boundaries (PL-73, CLK-1, PL-79). */
export function effectiveLiveMinute(live, nowMs, { minMinute = null } = {}) {
  const stale = !live?.suspended && isFeedStale(live, nowMs);
  if (!live || !Number.isInteger(live.minute) || live.minute < 0) {
    return { minute: null, minuteAdded: null, stale };
  }
  const minuteAdded =
    Number.isInteger(live.minuteAdded) && live.minuteAdded > 0
      ? live.minuteAdded
      : null;
  if (
    live.status !== "in_play" ||
    live.suspended === true ||
    live.period === "penalties" ||
    minuteAdded != null
  ) {
    return { minute: live.minute, minuteAdded, stale };
  }
  const ceiling =
    live.period === "first_half" || (live.period == null && live.minute <= 45)
      ? 45
      : live.period === "second_half" ||
          (live.period == null && live.minute <= 90)
        ? 90
        : live.minute <= 105
          ? 105
          : 120;
  // CLK-1: never extrapolate backwards when reported stoppage minute already meets or exceeds the period ceiling (e.g. 93' in second_half).
  if (live.minute >= ceiling) {
    return { minute: live.minute, minuteAdded: null, stale };
  }
  let minute = live.minute;
  if (Number.isFinite(nowMs)) {
    // R2-P2-12 / PR#392 P2: anchor clock ticking to updatedAt and freeze at the stale boundary (fresh + STALE_FEED_MS - 1)
    // so crossing 180 s never rewinds a displayed minute (e.g. 32' -> 30') on list/nav/home cards.
    const anchor = Date.parse(live.updatedAt || "");
    const fresh = Date.parse(live.freshAt || live.updatedAt || "");
    const effNow = Number.isFinite(fresh)
      ? Math.min(nowMs, fresh + STALE_FEED_MS - 1)
      : nowMs;
    if (Number.isFinite(anchor) && effNow > anchor) {
      const elapsedMin = Math.floor((effNow - anchor) / 60_000);
      if (elapsedMin > 0) minute = Math.min(ceiling, live.minute + elapsedMin);
    }
  }
  if (
    Number.isInteger(minMinute) &&
    minMinute > minute &&
    minMinute <= ceiling
  ) {
    minute = minMinute;
  }
  return { minute, minuteAdded: null, stale };
}

/** The feed runs the page: it has a state, the match has started, and the base has not taken the score over. */
/** Where the page's HTML keeps the state that it was drawn with (server/live-match.js). */
export const liveFirstKey = (id) => `live-first:${id}`;

export const liveRunning = (live) =>
  Boolean(
    live && live.status !== "scheduled" && live.families?.score !== "core",
  );

/**
 * A player's performance ({ row, match } of /api/read/performance) while his match is played: the base has neither the
 * score nor his figures before the match's statistics are in, so they come from the feed. A figure the base has stays.
 * His goals and assists are said only when the feed names as many goals as the score counts, and only once he has played.
 */
export function livePerformance(row, match, live) {
  const score = live?.score;
  if (
    !match ||
    match.home.score != null ||
    live?.match !== match.id ||
    !liveRunning(live) ||
    !Number.isInteger(score?.home) ||
    !Number.isInteger(score?.away)
  )
    return { row, match };
  const scored = {
    ...match,
    home: { ...match.home, score: score.home },
    away: { ...match.away, score: score.away },
  };
  const events = (live.events || []).filter(
    (e) => e && !e.cancelled && e.period !== "penalties",
  );
  const goals = events.filter((e) => GOALS.has(e.type));
  const isPlaying =
    row.starter === true ||
    events.some((e) => e.type === "substitution" && e.player === row.playerId);
  const count = (test) => goals.filter(test).length;
  if (
    !isPlaying ||
    ["home", "away"].some(
      (side) => count((e) => e.teamId === match[side].id) !== score[side],
    ) ||
    goals.some((e) => !e.player || !sideOf(e.teamId, match))
  )
    return { row, match: scored };
  return {
    row: {
      ...row,
      goals:
        row.goals ??
        count((e) => e.type !== "own_goal" && e.player === row.playerId),
      assists:
        row.assists ??
        count((e) => e.type === "goal" && e.relatedPlayer === row.playerId),
    },
    match: scored,
  };
}

function abandonedStatusInfo(statusReason) {
  const clock =
    statusReason === "postponed"
      ? "Reporté"
      : statusReason === "canceled"
        ? "Annulé"
        : statusReason === "awarded"
          ? "Forfait"
          : null;
  return clock
    ? { label: clock, clock, tone: "over", statusReason }
    : {
        label: "Match arrêté",
        clock: "Arrêté",
        tone: "over",
        statusReason: "abandoned",
      };
}

const count = (n) => Number.isInteger(n) && n >= 0;
const scorePair = (pair) =>
  count(pair?.home) && count(pair?.away) ? [pair.home, pair.away] : null;

/** The words of the state: { label, clock, tone } with tone "live" (in play), "pause", "stale" or "over". */
export function liveStatus(live, nowMs, { minMinute = null } = {}) {
  if (!liveRunning(live)) return null;
  if (live.status === "finished")
    return { label: "Résultat provisoire", clock: "Terminé", tone: "over" };
  if (live.status === "abandoned")
    return abandonedStatusInfo(live.statusReason);
  if (live.suspended === true || live.status === "suspended") {
    const hasMin = Number.isInteger(live.minute) && live.minute >= 0;
    const clock = hasMin
      ? liveMinute(live.minute, live.minuteAdded, live.period)
      : "Interrompu";
    return {
      label: hasMin ? `Interrompu · ${clock}` : "Interrompu",
      clock,
      tone: "pause",
      suspended: true,
      ...(hasMin ? { period: "Interrompu" } : {}),
    };
  }
  if (live.status === "half_time")
    return { label: "Mi-temps", clock: "Mi-temps", tone: "pause" };
  const kicks = live.period === "penalties";
  const eff = Number.isFinite(nowMs)
    ? effectiveLiveMinute(live, nowMs, { minMinute })
    : live;
  const stale = Number.isFinite(nowMs) && eff.stale;
  const clock = kicks
    ? LIVE_PERIODS.penalties
    : count(eff.minute)
      ? liveMinute(eff.minute, eff.minuteAdded, live.period)
      : null;
  const text = stale ? "Fil en pause" : "En direct";
  return {
    label: clock ? text + " · " + clock : text,
    clock: clock || "En direct",
    tone: stale ? "stale" : "live",
    period: LIVE_PERIODS[live.period] || null,
  };
}

/**
 * Compact live state for an Overview (« Vue d'ensemble ») ticker card (`ComingTick`) and `/matchs` rows:
 * `{ tone, showDot, clock, scores, penalties, isOver, suspended }`.
 */
export function liveTickState(
  live,
  {
    isLive = false,
    kickoffText = "",
    t = (k) => k,
    now = null,
    minMinute = null,
  } = {},
) {
  if (!isLive) {
    return {
      tone: null,
      showDot: false,
      clock: kickoffText,
      scores: null,
      isOver: false,
    };
  }
  const scores = scorePair(live?.score);
  const penalties = scorePair(live?.penalties);
  const result = { scores, ...(penalties && { penalties }) };
  if (live?.status === "finished" || live?.status === "abandoned") {
    const finished = live.status === "finished",
      reason = live.statusReason;
    const clock = finished
      ? t("common.finished")
      : reason === "postponed"
        ? t("calendar.postponed")
        : reason === "canceled"
          ? t("calendar.canceled")
          : reason === "awarded"
            ? t("calendar.awarded")
            : t("common.abandoned");
    return {
      tone: "over",
      showDot: false,
      clock,
      ...result,
      isOver: finished || (reason === "awarded" && Boolean(scores)),
    };
  }
  const state = liveStatus(live, now, { minMinute });
  if (!state)
    return {
      tone: "live",
      showDot: true,
      clock: t("common.live"),
      scores: null,
      isOver: false,
    };
  const clock = state.suspended
    ? count(live.minute)
      ? state.clock
      : t("calendar.suspended")
    : live.status === "half_time"
      ? t("common.halfTime")
      : live.period === "penalties"
        ? t("common.penaltiesShort")
        : count(live.minute)
          ? state.clock
          : t("common.live");
  return {
    tone: state.tone,
    showDot: true,
    clock,
    ...result,
    isOver: false,
  };
}

const sideOf = (teamId, match) =>
  teamId === match?.home?.id
    ? "home"
    : teamId === match?.away?.id
      ? "away"
      : null;
// The first half is being played, or it has just ended.
const beforeSecondHalf = (live) =>
  live?.period === "first_half" ||
  (live?.status === "half_time" && !live.period && !(live.minute > 60));
// A first-half event: the feed says so; without a period, the state of the match does, else its place.
const inFirstHalf = (e, live) =>
  e.period
    ? e.period === "first_half"
    : beforeSecondHalf(live) ||
      placeOf({ ...e, minute: e.minute ?? 0 }) === "first";
// What proves the break: a later period, or a minute that the first half does not reach.
const isPastBreak = (e) =>
  e.period ? e.period !== "first_half" : e.minute > 60;
// The shoot-out alone never establishes duration. A feed with no earlier
// periods may still give a 120-minute clock at the start of the kicks.
export function inExtraTime(live) {
  if (live?.status === "finished" && typeof live.extraTime === "boolean")
    return live.extraTime;
  return (
    live?.period === "extra_time" ||
    (live?.period === "penalties" && live.minute === 120) ||
    live?.events?.some(
      (e) =>
        !e.cancelled &&
        (e.period === "extra_time" ||
          (live.minute >= 120 &&
            live.status === "finished" &&
            e.period == null &&
            e.minute > 105)),
    ) === true
  );
}
const isExtraEvent = (e, inExtra) =>
  e.period === "extra_time" ||
  (inExtra && e.period == null && (e.minute ?? 0) > 90);
const phaseOf = (e, inExtra, live) =>
  inFirstHalf(e, live) ? 1 : isExtraEvent(e, inExtra) ? 3 : 2;
// While the first half is still in progress (or just ended), sort a minute-only
// change with the other stoppage-time events. Leave the source period alone.
const liveOrder = (e, live) =>
  beforeSecondHalf(live) && restartChange(e) ? { ...e, firstHalf: true } : e;
function rawFeedEvents(live) {
  const list = (live?.events || []).filter(
    (e) => EVENT_LABELS[e.type] && e.period !== "penalties",
  );
  const inExtra = inExtraTime(live);
  list.sort(
    (a, b) =>
      phaseOf(a, inExtra, live) - phaseOf(b, inExtra, live) ||
      byClock(liveOrder(a, live), liveOrder(b, live)) ||
      a.seq - b.seq,
  );
  return { list, inExtra };
}

/**
 * The feed's events, oldest first, each with its side, its words and, for a goal that stands,
 * the score it made. `names`: Map of player id → name (the line-ups), for the players the
 * feed only names by id (the passer of a goal, the player a substitute replaces).
 * Shoot-out kicks are left to liveShootout.
 */
export function liveEvents(live, match, names = new Map()) {
  let score = { home: 0, away: 0 };
  return rawFeedEvents(live).list.map((e) => {
    const side = sideOf(e.teamId, match);
    const goal = GOALS.has(e.type);
    if (goal && !e.cancelled && score) {
      if (side) score[side]++;
      else score = null;
    }
    const stripAssist = (value) =>
      typeof value === "string" && e.type === "goal"
        ? cleanLivePlayerName(value.replace(/^\s*assist\s+by(?:\s+|$)/i, ""))
        : cleanLivePlayerName(value);
    const other =
      stripAssist(e.relatedPlayerName) ||
      (e.relatedPlayer
        ? cleanLivePlayerName(names.get(e.relatedPlayer))
        : null);
    const name =
      cleanLivePlayerName(e.playerName) ||
      (e.player ? cleanLivePlayerName(names.get(e.player)) : null);
    return {
      seq: e.seq,
      type: e.type,
      side,
      minute: liveMinute(e.minute, e.minuteAdded, e.period),
      firstHalf: inFirstHalf(e, live),
      period: e.period || null,
      label: EVENT_LABELS[e.type],
      name,
      player: e.player || null,
      detail: e.cancelled
        ? "Annulé (VAR)"
        : e.type === "substitution"
          ? other && `à la place de ${other}`
          : e.type === "goal"
            ? other && `Passe de ${other}`
            : e.type === "penalty_goal"
              ? "Penalty"
              : e.type === "own_goal"
                ? "Contre son camp"
                : null,
      cancelled: Boolean(e.cancelled),
      goal,
      score:
        goal && !e.cancelled && score ? `${score.home}–${score.away}` : null,
    };
  });
}

/**
 * The page's feed, newest first: the events with the match's moments between them (kick-off,
 * half-time with its score, extra time, the end). A moment is a row { marker, label, score }.
 */
export function liveFeed(live, match, names) {
  if (!liveRunning(live)) return [];
  const { list: raw, inExtra } = rawFeedEvents(live);
  const events = liveEvents(live, match, names);
  // Pre-kickoff abandoned / canceled feed (null score, null minute, zero events): omit synthetic kickoff row.
  const hasFullScore =
    Number.isInteger(live.score?.home) && Number.isInteger(live.score?.away);
  const hasAnyScore =
    Number.isInteger(live.score?.home) || Number.isInteger(live.score?.away);
  const hasAnyMinute = Number.isInteger(live.minute) && live.minute >= 0;
  const abandonedLabel = abandonedStatusInfo(live.statusReason).label;
  if (
    live.status === "abandoned" &&
    !events.length &&
    !hasAnyScore &&
    !hasAnyMinute
  ) {
    return [{ marker: "abandoned", label: abandonedLabel }];
  }
  const rows = [{ marker: "kickoff", label: "Coup d’envoi" }];
  const divider = (marker, label, score) =>
    rows.push({ marker, label, ...(score && { score }) });
  const score = hasFullScore ? `${live.score.home}–${live.score.away}` : null;
  const finalEvScore = events.filter((e) => e.score).at(-1)?.score || "0–0";
  const eventsMatchScore =
    finalEvScore === score &&
    !events.some((e) => e.goal && !e.cancelled && !e.side);
  const tally = (list) => {
    if (!eventsMatchScore) return null;
    const last = list.filter((e) => e.score).at(-1);
    return last ? last.score : "0–0";
  };
  const first = events.filter((e) => e.firstHalf);
  const extra = events.filter(
    (e, i) => !e.firstHalf && isExtraEvent(raw[i], inExtra),
  );
  const regular = events.filter(
    (e, i) => !e.firstHalf && !isExtraEvent(raw[i], inExtra),
  );
  const pastFirstHalf =
    live.status === "half_time" ||
    live.status === "finished" ||
    [live, ...raw].some(isPastBreak);
  rows.push(...first);
  if (pastFirstHalf) {
    // TL-1: at regulation first-half break, authoritative live.score wins over empty/incomplete events;
    // at extra-time halftime (period === "extra_time" or minute > 60), keep first-half event tally.
    const isRegHalfTime =
      live.status === "half_time" &&
      live.period !== "extra_time" &&
      live.period !== "penalties" &&
      !(Number.isInteger(live.minute) && live.minute > 60);
    const doubtful = raw.some(
      (e) =>
        GOALS.has(e.type) &&
        !e.cancelled &&
        !beforeSecondHalf(live) &&
        !halfOf(e) &&
        !isPastBreak(e),
    );
    divider(
      "half_time",
      "Mi-temps",
      isRegHalfTime && score ? score : doubtful ? null : tally(first),
    );
  }
  rows.push(...regular);
  if (inExtra)
    divider(
      "extra_time",
      LIVE_PERIODS.extra_time,
      tally([...first, ...regular]),
    );
  rows.push(...extra);
  if (
    live.period === "penalties" ||
    live.penalties ||
    (live.events || []).some((e) => !e.cancelled && e.period === "penalties")
  )
    divider("penalties", LIVE_PERIODS.penalties, score || tally(events));
  if (live.status === "finished") divider("full_time", "Fin du match", score);
  if (live.status === "abandoned")
    rows.push({ marker: "abandoned", label: abandonedLabel });
  return rows.reverse();
}

/** A shoot-out can be in progress even when its total is not known. */
export function liveShootout(live, match, names = new Map()) {
  const reported = scorePair(live?.penalties);
  const events = (live?.events || []).filter(
    (e) => e.period === "penalties" && !e.cancelled,
  );
  if (live?.period !== "penalties" && !events.length && !reported) return null;
  const out = { home: [], away: [] };
  let seen = false;
  let attributable = Boolean(match?.home?.id || match?.away?.id);
  for (const e of events.sort((a, b) => a.seq - b.seq)) {
    if (e.type !== "penalty_goal" && e.type !== "missed_penalty") continue;
    seen = true;
    const scored = e.type === "penalty_goal";
    const side = e.teamId && sideOf(e.teamId, match);
    if (!side) {
      if (scored) attributable = false;
      continue;
    }
    out[side].push({
      seq: e.seq,
      name:
        cleanLivePlayerName(e.playerName) ||
        (e.player ? cleanLivePlayerName(names.get(e.player)) : null),
      scored,
    });
  }
  const made = (list) => list.filter((k) => k.scored).length;
  const totals =
    reported ??
    (seen && attributable ? [made(out.home), made(out.away)] : null);
  return { ...out, totals, score: totals?.join("–") ?? "—" };
}

const STATS = [
  ["BallPossesion", "possessionPct", "Possession"],
  ["expected_goals", "xg", "Buts attendus · xG"],
  ["totalShots", "totalShots", "Tirs"],
  ["shotsOnTarget", "shotsOnTarget", "Tirs cadrés"],
  ["ShotsOffTarget", "shotsOffTarget", "Tirs non cadrés"],
  ["blocked_shots", "blockedShots", "Tirs contrés"],
  ["shots_inside_box", "shotsInsideBox", "Tirs dans la surface"],
  ["big_chance", "bigChances", "Grosses occasions"],
  ["keeper_saves", "keeperSaves", "Arrêts"],
  ["corners", "corners", "Corners"],
  ["Offsides", "offsides", "Hors-jeu", true],
  ["passes", "passes", "Passes tentées"],
  ["accurate_passes", "accuratePasses", "Passes réussies"],
  ["fouls", "fouls", "Fautes", true],
  ["yellow_cards", "yellowCards", "Cartons jaunes", true],
  ["red_cards", "redCards", "Cartons rouges", true],
];
const teamStats = (live, team) =>
  live.stats?.find((row) => row.teamId === team?.id);

/** The feed's team statistics as comparison rows (components/StatRows.jsx), or null until both sides have some. */
export function liveStatRows(live, match) {
  if (!live || live.families?.stats === "core") return null;
  const home = teamStats(live, match?.home);
  const away = teamStats(live, match?.away);
  if (!home || !away) return null;
  const rows = STATS.filter(
    ([, key]) => home[key] != null && away[key] != null,
  ).map(([key, field, label, lowerIsBetter]) => ({
    key,
    label,
    home: home[field],
    away: away[field],
    ...(lowerIsBetter ? { lowerIsBetter: true } : {}),
  }));
  return rows.length ? rows : null;
}

const ATTACK_STAT_KEYS = new Set([
  "expected_goals",
  "totalShots",
  "shotsOnTarget",
  "ShotsOffTarget",
  "blocked_shots",
  "shots_inside_box",
  "big_chance",
]);

/**
 * Split live stat rows into an optional full-width Possession hero row plus two balanced
 * groups (Attack & shots vs Play & discipline) for wide full-width presentation.
 */
export function liveStatGroups(rows) {
  if (!Array.isArray(rows) || !rows.length)
    return { possession: null, groups: [] };
  let possession = null;
  const attack = [];
  const play = [];
  for (const row of rows) {
    if (row.key === "BallPossesion") possession = row;
    else if (ATTACK_STAT_KEYS.has(row.key)) attack.push(row);
    else play.push(row);
  }
  const groups = [];
  if (attack.length)
    groups.push({
      key: "attack",
      titleKey: "match.live.statsGroupAttack",
      rows: attack,
    });
  if (play.length)
    groups.push({
      key: "play",
      titleKey: "match.live.statsGroupPlay",
      rows: play,
    });
  return { possession, groups };
}

/**
 * Derived live match insights for the 1/4 companion card beside Win Probability:
 * - probability shift since kick-off & biggest turning-point goal (from `chart`);
 * - derived efficiency ratios (xG/shot, Goals − xG, shot accuracy, pass accuracy, box shot share);
 * - match management (substitutions made, yellow/red cards, tactical formations).
 * Strictly zero fabrication: omits any item whose backing live data is absent.
 */
export function liveInsights(
  live,
  match,
  { chart = null, lineups = null } = {},
) {
  if (!live) return null;
  // 1. Probability dynamics (directly complements the 3/4 Win Probability chart beside it).
  let probShift = null;
  let turningPoint = null;
  if (chart?.start && chart?.end) {
    const startH = Math.round(chart.start.home * 100);
    const startA = Math.round(chart.start.away * 100);
    const endH = Math.round(chart.end.home * 100);
    const endA = Math.round(chart.end.away * 100);
    if ([startH, startA, endH, endA].every(Number.isFinite)) {
      probShift = { home: endH - startH, away: endA - startA };
    }
    const swung = (chart.goals || []).filter(
      (g) => Number.isFinite(g.from) && Number.isFinite(g.to),
    );
    if (swung.length) {
      let best = swung[0];
      for (const g of swung) {
        const curDiff = Math.abs(g.to - g.from);
        const bestDiff = Math.abs(best.to - best.from);
        if (
          curDiff > bestDiff ||
          (curDiff === bestDiff && g.minute >= best.minute)
        )
          best = g;
      }
      turningPoint = {
        minute: best.at ?? best.minute,
        side: best.side,
        label: best.label,
        deltaPct: Math.round((best.to - best.from) * 100),
      };
    }
  }

  // 2. Derived efficiency metrics from live team stats (distinct from raw counts in StatRows).
  const homeStats = teamStats(live, match?.home);
  const awayStats = teamStats(live, match?.away);
  const efficiency = [];
  if (homeStats && awayStats) {
    const both = (key) =>
      Number.isFinite(homeStats[key]) && Number.isFinite(awayStats[key]);
    function ratio(key, numerator, denominator, kind = "percent") {
      if (
        !both(numerator) ||
        !both(denominator) ||
        !(homeStats[denominator] > 0 || awayStats[denominator] > 0)
      )
        return;
      const value = (stats) => {
        if (stats[denominator] <= 0) return null;
        const part = stats[numerator] / stats[denominator];
        return kind === "percent"
          ? Math.min(100, Math.round(part * 100))
          : part;
      };
      efficiency.push({
        key,
        labelKey: "match.live." + key,
        kind,
        home: value(homeStats),
        away: value(awayStats),
      });
    }
    ratio("xgPerShot", "xg", "totalShots", "decimal");
    if (
      both("xg") &&
      Number.isInteger(live.score?.home) &&
      Number.isInteger(live.score?.away)
    ) {
      efficiency.push({
        key: "finishing",
        labelKey: "match.live.finishing",
        kind: "signedDecimal",
        home: live.score.home - homeStats.xg,
        away: live.score.away - awayStats.xg,
      });
    }
    ratio("shotAccuracy", "shotsOnTarget", "totalShots");
    ratio("passAccuracy", "accuratePasses", "passes");
    if (efficiency.length < 4)
      ratio("boxShotShare", "shotsInsideBox", "totalShots");
  }

  // 3. Match management: substitutions, cards, tactical formations.
  const subs = { home: 0, away: 0 };
  const eventYellows = { home: 0, away: 0 };
  const eventReds = { home: 0, away: 0 };
  for (const e of live.events || []) {
    if (!e || e.cancelled || e.period === "penalties") continue;
    const side = sideOf(e.teamId, match);
    if (!side) continue;
    if (e.type === "substitution") subs[side] += 1;
    else if (e.type === "yellow_card") eventYellows[side] += 1;
    else if (e.type === "red_card") eventReds[side] += 1;
  }
  const intOr = (v) => (count(v) ? v : 0);
  const discipline = (side, stats) => ({
    yellow: Math.max(intOr(stats?.yellowCards), eventYellows[side]),
    red: Math.max(
      intOr(stats?.redCards),
      intOr(live.reds?.[side]),
      eventReds[side],
    ),
  });
  const cards = {
    home: discipline("home", homeStats),
    away: discipline("away", awayStats),
  };
  const homeFormation =
    lineups?.home?.formation || match?.home?.formation || null;
  const awayFormation =
    lineups?.away?.formation || match?.away?.formation || null;
  const formations =
    homeFormation || awayFormation
      ? { home: homeFormation, away: awayFormation }
      : null;

  return {
    probShift,
    turningPoint,
    efficiency,
    subs,
    cards,
    formations,
  };
}

/**
 * Available match tabs while a live feed runs the page (PL-76): hides post-match tabs that would 404
 * until their core families are collected (`stats` unlocks on `families.stats === "core"`,
 * `overview` and `analyses` unlock on `families.events === "core"` or `match.status === "finished"`).
 */
export function liveMatchViews(live, match, liveView, allViews) {
  const finishedCore = match?.status === "finished";
  const hasStats = finishedCore || live?.families?.stats === "core";
  const hasEvents = finishedCore || live?.families?.events === "core";
  const allowed = new Set(["lineups", "standings", "context"]);
  if (hasStats) allowed.add("stats");
  if (hasEvents) {
    allowed.add("overview");
    allowed.add("analyses");
  }
  // GH #404: once the match is finished or abandoned in the live feed, never label its primary tab "Direct".
  const liveOver = live?.status === "finished" || live?.status === "abandoned";
  const primary =
    liveOver && Array.isArray(liveView)
      ? [
          liveView[0],
          hasEvents ? "match.liveFeedTitle" : "match.tab.summary",
          liveView[2],
        ]
      : liveView;
  return [primary, ...(allViews || []).filter(([key]) => allowed.has(key))];
}

/**
 * Convert live feed events into `lineupView()`'s core-event shape so `Compositions` renders live goals,
 * cards, sub-offs, and `Entrés en jeu` while core `/events` is not yet collected (PL-76).
 */
export function liveEventsToLineupEvents(live) {
  const out = [];
  for (const e of live?.events || []) {
    if (!e || e.cancelled || e.period === "penalties") continue;
    const goal = GOALS.has(e.type);
    if (goal || e.type === "yellow_card" || e.type === "red_card") {
      if (!e.player) continue;
      out.push({
        event_type: goal
          ? "goal"
          : e.type === "yellow_card"
            ? "yellowcard"
            : "redcard",
        ...(goal && { is_own_goal: e.type === "own_goal" }),
        minute: e.minute,
        minuteAdded: e.minuteAdded,
        period: e.period,
        player: { id: e.player, name: cleanLivePlayerName(e.playerName) },
      });
    } else if (e.type === "substitution") {
      const outName = cleanLivePlayerName(e.relatedPlayerName);
      const inName = cleanLivePlayerName(e.playerName);
      out.push({
        event_type: "substitution",
        minute: e.minute,
        minuteAdded: e.minuteAdded,
        period: e.period,
        // Core /events puts outgoing player in `player` and incoming substitute in `sub_in_player`.
        player:
          e.relatedPlayer || outName
            ? { id: e.relatedPlayer || null, name: outName }
            : null,
        sub_in_player:
          e.player || inName ? { id: e.player || null, name: inName } : null,
      });
    }
  }
  return out.map((e) => liveOrder(e, live));
}

function compareLiveDocOrder(prev, next) {
  const pGen = Number.isFinite(prev.generation) ? prev.generation : 0;
  const nGen = Number.isFinite(next.generation) ? next.generation : 0;
  if (nGen !== pGen) return nGen - pGen;
  const pRev = Number.isFinite(prev.revision) ? prev.revision : 0;
  const nRev = Number.isFinite(next.revision) ? next.revision : 0;
  return nRev - pRev;
}

/**
 * Resolve one-shot provisional fallback updates against a retained terminal live snapshot.
 * - Missing (`null`) or older documents never overwrite a retained terminal result.
 * - Newer or equal terminal (`finished` / `abandoned`) documents replace the retained result.
 * - Strictly newer non-terminal documents (e.g. play resumed via ingestor `clear_provisional`)
 *   clear the withdrawn provisional finish so the page stops showing a stale final score.
 */
export function resolveProvisionalFallbackDoc(retained, ...updates) {
  const terminal = (doc) =>
    doc?.status === "finished" || doc?.status === "abandoned";
  let latest = retained;
  // A withdrawal in the cache still outranks an older finish in the follow-up read.
  for (const doc of updates) {
    if (!doc) continue;
    const order = latest ? compareLiveDocOrder(latest, doc) : 1;
    if (order > 0 || (order === 0 && terminal(doc))) latest = doc;
  }
  const data = terminal(latest) ? latest : null;
  return { data, cleared: Boolean(retained && !data) };
}
