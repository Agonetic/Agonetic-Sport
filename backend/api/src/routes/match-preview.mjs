/**
 * GET /api/matches/{id}/preview — pre-game tactical & contextual insights bundle.
 *
 * Reads api.match_preview_bundle(api.internal_id('match', $1)) in one snapshot (migration 221)
 * and computes:
 * - xpos: league position vs expected position (xPts rank) for both sides and table neighbors;
 * - congestion: nearest finished/upcoming matches within +/-10 days across all competitions;
 * - matchup: attacking-third channel volumes vs opposing 9-slot defensive concessions (GI, xG,
 *   and xT only when genuinely collected);
 * - style: 8 bipolar tactical axes with cohort percentiles;
 * - similarSides: performance vs league opponents sharing the rival's top 3 traits;
 * - players: rotation risk, EB-shrunk to-score/assist probabilities scaled to match xG forecast,
 *   and historical xGI/90 vs the upcoming opponent.
 *
 * Strictly zero fabrication: missing inputs produce null (never synthetic 0s).
 */
import { createHash } from "node:crypto";
import { matchesEtag, reject, send } from "../http.mjs";
import { finishedMatchTtl } from "./matches.mjs";

export const SLOTS = ["LW", "CF", "RW", "CAM", "CDM", "CM", "LB", "CB", "RB"];

const num = (v) => {
  if (v == null || v === "") return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
};
const round = (v, d = 2) => (v == null || !Number.isFinite(v) ? null : Number(v.toFixed(d)));
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

/** Compute 0..100 cohort percentile rank for a raw numeric map { teamKey -> value }. */
export function percentileMap(entries, { invert = false, minTeams = 6 } = {}) {
  const valid = entries.filter(([, v]) => v != null && Number.isFinite(v));
  if (valid.length < minTeams) return new Map();
  const sorted = valid.sort((a, b) => a[1] - b[1]);
  const n = sorted.length;
  const out = new Map();
  let i = 0;
  while (i < n) {
    let j = i;
    while (j + 1 < n && sorted[j + 1][1] === sorted[i][1]) j++;
    // Match the worker's team percentiles: clubs below, plus half the tied clubs.
    const pct = Math.round((100 * (i + (j - i + 1) / 2)) / n);
    for (let k = i; k <= j; k++) out.set(sorted[k][0], invert ? 100 - pct : pct);
    i = j + 1;
  }
  return out;
}

/** Build league position vs xPos comparison. */
export function buildXPos(raw) {
  const xp = raw?.xpos;
  if (!xp) return null;
  const sides = xp.sides || {};
  const byTeam = xp.by_team || {};
  const fmt = (row) => {
    if (!row) return null;
    const tablePos = num(row.table_pos);
    const xpos = num(row.xpos);
    const leagueSize = num(row.league_size);
    if (tablePos == null || xpos == null || leagueSize == null || leagueSize < 4) return null;
    return {
      tablePos,
      xpos,
      delta: tablePos - xpos,
      xpts: round(num(row.xpts), 1),
      leagueSize,
    };
  };
  const home = fmt(sides.home);
  const away = fmt(sides.away);
  if (!home && !away) return null;
  const cleanByTeam = {};
  for (const [k, v] of Object.entries(byTeam)) {
    const n = num(v);
    if (n != null) cleanByTeam[k] = n;
  }
  return { home, away, byTeam: cleanByTeam };
}

/** Build multi-competition schedule congestion (+/-10 days around kickoff). */
export function buildCongestion(raw) {
  const rows = Array.isArray(raw?.congestion) ? raw.congestion : [];
  return rows
    .map((r) => {
      const daysOffset = num(r.days_offset);
      if (daysOffset == null || daysOffset < 1 || daysOffset > 10) return null;
      return {
        side: r.side === "home" ? "home" : "away",
        relation: r.relation === "after" ? "after" : "before",
        daysOffset: Math.round(daysOffset),
        competition: r.competition_name || null,
        opponent: r.opponent_name || null,
        venue: r.venue === "home" ? "home" : "away",
      };
    })
    .filter(Boolean);
}

/** Round 3 non-negative volumes into integer percentages that sum cleanly to 100. */
function shareTriple(l, c, r) {
  const tot = l + c + r;
  if (!(tot > 0)) return [0, 0, 0];
  const raw = [(100 * l) / tot, (100 * c) / tot, (100 * r) / tot];
  const floors = raw.map(Math.floor);
  let rem = 100 - floors.reduce((a, b) => a + b, 0);
  const order = raw.map((v, i) => [v - floors[i], i]).sort((a, b) => b[0] - a[0]);
  for (let k = 0; k < rem; k++) floors[order[k][1]] += 1;
  return floors;
}

/** Build unified Matchup tactique payload (attacking channels + 9-slot defensive concessions). */
export function buildMatchup(raw) {
  const attRaw = raw?.attacking_zones || {};
  const defRows = Array.isArray(raw?.defensive_weak_spots) ? raw.defensive_weak_spots : [];

  const fmtAtt = (a) => {
    if (!a) return null;
    const matches = num(a.matches) ?? 0;
    const left = Math.max(0, num(a.left) ?? 0);
    const centre = Math.max(0, num(a.centre) ?? 0);
    const right = Math.max(0, num(a.right) ?? 0);
    const total = left + centre + right;
    if (matches < 2 || !(total > 0)) return null;
    const [ls, cs, rs] = shareTriple(left, centre, right);
    return {
      matches,
      total: Math.round(total),
      source: a.source || "heatmaps",
      channels: {
        left: { actions: Math.round(left), share: ls },
        centre: { actions: Math.round(centre), share: cs },
        right: { actions: Math.round(right), share: rs },
      },
    };
  };

  const attacking = { home: fmtAtt(attRaw.home), away: fmtAtt(attRaw.away) };

  const fmtDef = (side) => {
    const rows = defRows.filter((r) => r.side === side);
    if (!rows.length) return null;
    const bySlot = new Map(rows.map((r) => [r.slot, r]));
    const matches = Math.max(...rows.map((r) => num(r.matches) ?? 0));
    const xgMatches = Math.max(...rows.map((r) => num(r.xg_matches) ?? 0));
    const xtMatches = Math.max(...rows.map((r) => num(r.xt_matches) ?? 0));
    if (matches < 2) return null;
    const hasXg = xgMatches >= 2;
    const hasXt = xtMatches >= 3 && rows.some((r) => r.xt != null && num(r.xt) != null);

    const gi = {};
    const xg = hasXg ? {} : null;
    const xt = hasXt ? {} : null;
    for (const slot of SLOTS) {
      const r = bySlot.get(slot);
      gi[slot] = round((num(r?.gi) ?? 0) / matches, 2);
      if (xg) xg[slot] = round(((num(r?.xg) ?? 0) + (num(r?.xa) ?? 0)) / xgMatches, 2);
      if (xt) xt[slot] = round((num(r?.xt) ?? 0) / xtMatches, 2);
    }
    const samples = { gi: matches };
    if (xg) samples.xg = xgMatches;
    if (xt) samples.xt = xtMatches;
    return { matches, gi, xg, xt, samples };
  };

  const defensive = { home: fmtDef("home"), away: fmtDef("away") };
  if (!attacking.home || !attacking.away || !defensive.home || !defensive.away) return null;

  const availableMetrics = ["gi"];
  if (defensive.home.xg && defensive.away.xg) availableMetrics.push("xg");
  if (defensive.home.xt && defensive.away.xt) availableMetrics.push("xt");

  const sampleMatches = Math.min(
    attacking.home.matches,
    attacking.away.matches,
    defensive.home.matches,
    defensive.away.matches,
  );

  return { sampleMatches, availableMetrics, attacking, defensive };
}

const invert = (metric) => metric && { score: 100 - metric.score, covered: metric.covered };

function blend(a, b, weightA = 1, weightB = 1) {
  if (!a || !b) return a ?? b;
  return {
    score: (weightA * a.score + weightB * b.score) / (weightA + weightB),
    covered: Math.min(a.covered, b.covered),
    blended: true,
  };
}

function rankedMetrics(metrics, minTeams) {
  const ranks = percentileMap([...metrics].map(([key, m]) => [key, m?.score]), { minTeams });
  return new Map([...ranks].map(([key, score]) => [key, { score, covered: metrics.get(key).covered }]));
}

/** Build 8 bipolar style axes from league cohort percentiles + pre-aggregated advanced metrics. */
export function buildStyleAndTraits(raw) {
  const m = raw?.match;
  if (!m) return { style: null, similarSides: null };
  const homeKey = num(m.home_team_key);
  const awayKey = num(m.away_team_key);
  const pctRows = Array.isArray(raw.style_percentiles) ? raw.style_percentiles : [];
  const advRows = Array.isArray(raw.style_advanced) ? raw.style_advanced : [];
  const matches = Array.isArray(raw.edition_matches) ? raw.edition_matches : [];

  const pctByTeam = new Map();
  for (const r of pctRows) {
    const tk = num(r.team_key);
    const score = num(r.percentile);
    const covered = num(r.covered_matches) ?? 0;
    if (tk == null || score == null || covered < 4) continue;
    if (!pctByTeam.has(tk)) pctByTeam.set(tk, new Map());
    pctByTeam.get(tk).set(r.metric_key, { score, covered });
  }

  function advanced(field, count) {
    const values = new Map();
    for (const row of advRows) {
      const tk = num(row.team_id);
      const covered = num(row[count]);
      if (tk != null && covered >= 4) values.set(tk, { score: num(row[field]), covered });
    }
    return rankedMetrics(values);
  }
  const pressing = advanced("counterpress_5s", "counterpress_n");
  const defensiveLine = advanced("def_line_x", "def_line_n");
  const directness = advanced("direct_speed", "direct_speed_n");

  const byTeam = new Map();
  for (const [tk, metrics] of pctByTeam) {
    const get = (key) => metrics.get(key);
    byTeam.set(tk, {
      pressing: pressing.get(tk) ?? get("ppda_approx"),
      physicality: blend(get("duels_pct"), get("aerials_pct")),
      defensiveLine: defensiveLine.get(tk) ?? get("field_tilt_pct"),
      control: blend(get("pass_accuracy_pct"), get("possession_pct"), 3, 2),
      directness: blend(get("directness_pct"), invert(get("possession_pct"))),
      risk: blend(invert(get("xg_per_shot")), invert(get("box_shots_pct"))),
      width: get("crosses_pm"),
      intensity: blend(get("def_actions_adj"), get("fouls_pm")),
    });
  }
  // Rank blended scores before rounding, using the five-club minimum for published
  // indicators. Single-source axes already carry league percentiles.
  for (const key of ["physicality", "control", "directness", "risk", "intensity"]) {
    const values = new Map([...byTeam].map(([tk, row]) => [tk, row[key]]));
    if (![...values.values()].some((value) => value?.blended)) continue;
    const ranks = rankedMetrics(values, 5);
    for (const [tk, row] of byTeam) row[key] = ranks.get(tk);
  }
  for (const [tk, row] of byTeam) row.directness = directness.get(tk) ?? row.directness;

  const home = byTeam.get(homeKey);
  const away = byTeam.get(awayKey);
  const axes = [];
  let coveredMatches = Infinity;
  for (const [key, h] of Object.entries(home ?? {})) {
    const a = away?.[key];
    if (!h || !a) continue;
    coveredMatches = Math.min(coveredMatches, h.covered, a.covered);
    axes.push({ key, homePct: h.score, awayPct: a.score });
  }
  const style = axes.length >= 4 ? { coveredMatches, settled: coveredMatches >= 8, axes } : null;
  const similarSides = buildSimilarSides({ homeKey, awayKey, pctByTeam, byTeam, matches });
  return { style, similarSides };
}

const OPPOSITE_TRAIT = {
  patient: "direct",
  direct: "patient",
  low_block: "high_press",
  high_press: "low_block",
  combative: "clean",
  clean: "combative",
};

function buildSimilarSides({ homeKey, awayKey, pctByTeam, byTeam, matches }) {
  if (homeKey == null || awayKey == null || pctByTeam.size < 8 || matches.length < 20) return null;
  const allTeams = [...pctByTeam.keys()];

  // First-half scoring rate per team across edition_matches (for "fast_starting" trait)
  const fhStats = new Map();
  for (const g of matches) {
    const h = num(g.home_team_id);
    const a = num(g.away_team_id);
    const hht = num(g.home_score_ht);
    const aht = num(g.away_score_ht);
    if (h != null && hht != null) {
      const s = fhStats.get(h) || { g: 0, n: 0 };
      s.g += hht;
      s.n += 1;
      fhStats.set(h, s);
    }
    if (a != null && aht != null) {
      const s = fhStats.get(a) || { g: 0, n: 0 };
      s.g += aht;
      s.n += 1;
      fhStats.set(a, s);
    }
  }
  const fastStart = rankedMetrics(new Map(
    [...fhStats].filter(([, s]) => s.n >= 3).map(([tk, s]) => [tk, { score: s.g / s.n, covered: s.n }]),
  ));

  const traitScores = new Map();
  for (const [tk, ax] of byTeam) {
    const metrics = pctByTeam.get(tk);
    traitScores.set(tk, {
      fast_starting: fastStart.get(tk),
      combative: ax.intensity,
      physical: ax.physicality,
      patient: blend(metrics.get("possession_pct"), metrics.get("pass_accuracy_pct")),
      clean: blend(metrics.get("yellow_pm"), invert(metrics.get("fouls_pm"))),
      low_block: invert(ax.defensiveLine),
      high_press: ax.pressing,
      direct: ax.directness,
      wide: ax.width,
      set_piece: metrics.get("set_share_pct"),
    });
  }

  // Per-club finished match log
  const gamesOf = (tk) =>
    matches
      .filter((g) => num(g.home_team_id) === tk || num(g.away_team_id) === tk)
      .map((g) => {
        const isHome = num(g.home_team_id) === tk;
        const gf = num(isHome ? g.home_score : g.away_score);
        const ga = num(isHome ? g.away_score : g.home_score);
        const xgf = num(isHome ? g.home_xg : g.away_xg);
        const xga = num(isHome ? g.away_xg : g.home_xg);
        const opp = num(isHome ? g.away_team_id : g.home_team_id);
        const pts = gf > ga ? 3 : gf === ga ? 1 : 0;
        return { opp, gf, ga, xgf, xga, pts };
      });

  let coveredMatches = Infinity;
  const rowsFor = (subjectKey, rivalKey) => {
    const rivalTraits = traitScores.get(rivalKey);
    if (!rivalTraits) return [];
    const rankedTraits = Object.entries(rivalTraits)
      .filter(([, metric]) => metric?.score >= 55)
      .sort((a, b) => b[1].score - a[1].score);
    const allGames = gamesOf(subjectKey);
    if (allGames.length < 4) return [];
    const xgGames = allGames.filter((g) => g.xgf != null && g.xga != null);
    const baseXgf = xgGames.length >= 3 ? xgGames.reduce((s, g) => s + g.xgf, 0) / xgGames.length : null;
    const baseXga = xgGames.length >= 3 ? xgGames.reduce((s, g) => s + g.xga, 0) / xgGames.length : null;

    // The rival must score at least 55 and rank in the top 35% of possible opponents
    // (at least four places). Keep ties at the cutoff together.
    const peerCount = Math.max(4, Math.round(allTeams.length * 0.35));
    const out = [];
    for (const [trait, rival] of rankedTraits) {
      if (out.length === 3) break;
      if (out.some((row) => OPPOSITE_TRAIT[row.trait] === trait)) continue;
      const candidates = allTeams
        .filter((tk) => tk !== subjectKey && traitScores.get(tk)[trait]?.score >= 55)
        .sort((a, b) => traitScores.get(b)[trait].score - traitScores.get(a)[trait].score);
      const cutoff = candidates[peerCount - 1];
      const minimum = cutoff == null ? 55 : traitScores.get(cutoff)[trait].score;
      if (rival.score < minimum) continue;
      const sub = allGames.filter((g) => traitScores.get(g.opp)?.[trait]?.score >= minimum);
      if (sub.length < 2) continue;
      coveredMatches = Math.min(coveredMatches, rival.covered, ...sub.map((g) => traitScores.get(g.opp)[trait].covered));
      const subXg = sub.filter((g) => g.xgf != null && g.xga != null);
      const xgf = subXg.length >= 2 ? subXg.reduce((s, g) => s + g.xgf, 0) / subXg.length : null;
      const xga = subXg.length >= 2 ? subXg.reduce((s, g) => s + g.xga, 0) / subXg.length : null;
      const ppg = sub.reduce((s, g) => s + g.pts, 0) / sub.length;
      out.push({
        trait,
        matches: sub.length,
        xgFor: round(xgf, 1),
        xgForDelta: xgf != null && baseXgf != null ? round(xgf - baseXgf, 1) : null,
        xgAgainst: round(xga, 1),
        xgAgainstDelta: xga != null && baseXga != null ? round(xga - baseXga, 1) : null,
        ppg: round(ppg, 1),
      });
    }
    return out;
  };

  const home = rowsFor(homeKey, awayKey);
  const away = rowsFor(awayKey, homeKey);
  if (!home.length && !away.length) return null;
  return { coveredMatches, settled: coveredMatches >= 8, home, away };
}

/** Build per-player pre-game insights (rotation risk, EB to-score/assist %, vsOpponent xGI/90). */
export function buildPlayerInsights(raw) {
  const rows = Array.isArray(raw?.players) ? raw.players : [];
  if (!rows.length) return {};
  const fc = raw?.forecast || {};
  const lambdaBySide = {
    home: num(fc.home_goals),
    away: num(fc.away_goals),
  };

  // Pre-pass: compute unnormalized EB weights per side so toScore/assist shares sum coherently
  const PRIOR_G_PER90 = 0.08;
  const PRIOR_A_PER90 = 0.05;
  const PRIOR_MIN = 270;

  const sideSumG = { home: 0, away: 0 };
  const sideSumA = { home: 0, away: 0 };

  const enriched = rows.map((r) => {
    const side = r.side === "home" ? "home" : "away";
    const minutes = num(r.minutes) ?? 0;
    const starts = num(r.starts) ?? 0;
    const teamMatches = num(r.team_matches) ?? 0;
    const probableRole = r.probable_role || null;
    const probableShare = num(r.probable_share);
    const recentStarts = num(r.recent_starts) ?? 0;
    const recentMatches = num(r.recent_matches) ?? 0;
    const departed = Boolean(r.departed);
    const absent = probableRole === "absent" || departed;

    // Rotation risk
    let rotation = null;
    if (!absent) {
      let startRate = null;
      if (probableShare != null) startRate = probableShare;
      else if (recentMatches >= 3) startRate = recentStarts / recentMatches;
      else if (teamMatches >= 4) startRate = starts / teamMatches;
      if (startRate != null) {
        rotation = startRate >= 0.72 ? "low" : startRate >= 0.42 ? "medium" : "high";
      }
    }

    const minsPct = teamMatches > 0 ? Math.round(clamp((minutes / (teamMatches * 90)) * 100, 0, 100)) : null;

    // Expected minutes share in upcoming match (0..0.95)
    let expMinShare = 0;
    if (!absent) {
      const avgMinPerStart = starts > 0 ? clamp(minutes / starts, 45, 90) : 72;
      if (probableRole === "starter") expMinShare = clamp(avgMinPerStart / 90, 0.55, 0.96);
      else if (probableShare != null) expMinShare = clamp(probableShare * (avgMinPerStart / 90), 0.12, 0.92);
      else if (teamMatches > 0) expMinShare = clamp(minutes / (teamMatches * 90), 0.08, 0.94);
      else expMinShare = 0.45;
    }

    const xg = num(r.xg);
    const xgMin = num(r.xg_min) ?? 0;
    const xa = num(r.xa);
    const xaMin = num(r.xa_min) ?? 0;

    let wg = null;
    let wa = null;
    if (!absent && xg != null && xgMin >= 90) {
      const xg90Eb = (xg + PRIOR_G_PER90 * (PRIOR_MIN / 90)) / ((xgMin + PRIOR_MIN) / 90);
      wg = Math.max(0, xg90Eb * expMinShare);
      sideSumG[side] += wg;
    }
    if (!absent && xa != null && xaMin >= 90) {
      const xa90Eb = (xa + PRIOR_A_PER90 * (PRIOR_MIN / 90)) / ((xaMin + PRIOR_MIN) / 90);
      wa = Math.max(0, xa90Eb * expMinShare);
      sideSumA[side] += wa;
    }

    const xgiPer90 =
      xg != null && xa != null && xgMin >= 90 && xaMin >= 90
        ? round((xg * 90) / xgMin + (xa * 90) / xaMin, 2)
        : null;

    // Historical vs opponent
    const vsMatches = num(r.vs_matches) ?? 0;
    const vsMinutes = num(r.vs_minutes) ?? 0;
    const vsXgiMinutes = num(r.vs_xgi_minutes) ?? 0;
    const vsXg = num(r.vs_xg);
    const vsXa = num(r.vs_xa);
    let vsOpponent = null;
    if (vsMatches > 0 && vsMinutes >= 20) {
      vsOpponent = {
        matches: vsMatches,
        minutes: vsMinutes,
        goals: num(r.vs_goals) ?? 0,
        assists: num(r.vs_assists) ?? 0,
        xgiPer90:
          vsXgiMinutes >= 20 && vsXg != null && vsXa != null
            ? round(((vsXg + vsXa) * 90) / vsXgiMinutes, 2)
            : null,
      };
    }

    return {
      playerId: r.player_id,
      side,
      absent,
      departed,
      probableRole: departed ? "departed" : probableRole,
      rotation,
      minsPct,
      xgiPer90,
      wg,
      wa,
      vsOpponent,
    };
  });

  const out = {};
  for (const p of enriched) {
    const teamLambda = lambdaBySide[p.side];
    let toScorePct = null;
    let assistPct = null;
    if (!p.absent && teamLambda != null && teamLambda > 0) {
      if (p.wg != null && sideSumG[p.side] > 0) {
        const denomG = Math.max(sideSumG[p.side], teamLambda);
        const lpG = teamLambda * (p.wg / denomG);
        toScorePct = Math.round(clamp((1 - Math.exp(-lpG)) * 100, 0, 85));
      }
      if (p.wa != null && sideSumA[p.side] > 0) {
        const teamAssists = 0.72 * teamLambda;
        const denomA = Math.max(sideSumA[p.side], teamAssists);
        const lpA = teamAssists * (p.wa / denomA);
        assistPct = Math.round(clamp((1 - Math.exp(-lpA)) * 100, 0, 75));
      }
    }
    out[`${p.side}:${p.playerId}`] = {
      playerId: p.playerId,
      side: p.side,
      departed: p.departed,
      rotation: p.rotation,
      probableRole: p.probableRole,
      minsPct: p.minsPct,
      xgiPer90: p.xgiPer90,
      toScorePct,
      assistPct,
      vsOpponent: p.vsOpponent,
    };
  }
  return out;
}

/** Assemble the full public JSON payload from api.match_preview_bundle() output. */
export function buildPreviewPayload(raw) {
  if (!raw?.match) return null;
  const { style, similarSides } = buildStyleAndTraits(raw);
  return {
    match_id: raw.match.match_id,
    status: raw.match.status,
    xpos: buildXPos(raw),
    congestion: buildCongestion(raw),
    matchup: buildMatchup(raw),
    style,
    similarSides,
    players: buildPlayerInsights(raw),
  };
}

/** What a plan opens (docs/COMPTES_SITE.md section 16): where each side attacks, what the other concedes, their styles. */
export const PREVIEW_RESERVED = ["matchup", "style", "similarSides"];

/** Handle GET /api/matches/{id}/preview; `full` (depth=full), with the reserved parts. */
export async function serveMatchPreview(read, req, id, { clock = Date.now, full = false } = {}) {
  const rows = await read(
    "SELECT api.match_preview_bundle(api.internal_id('match', $1)) AS bundle",
    [id],
  );
  const raw = rows?.[0]?.bundle;
  if (!raw?.match) reject(404, "Match introuvable.");
  const data = buildPreviewPayload(raw);
  if (!full) for (const part of PREVIEW_RESERVED) delete data[part];
  const url = new URL(req.url);
  const hash = createHash("sha256")
    .update(`${url.pathname}|${raw.match.revision ?? 0}|${JSON.stringify(data)}`)
    .digest("hex");
  const etag = `W/"match-preview-v1-${hash}"`;
  const ttl =
    raw.match.status === "not_started"
      ? 120
      : finishedMatchTtl(raw.match.status, raw.match.kickoff_at, null, clock());
  if (req.method === "HEAD" || matchesEtag(req.headers.get("if-none-match"), etag)) {
    return send(req, null, 200, { etag, ttl });
  }
  return send(req, { data }, 200, { etag, ttl, maxBytes: 1024 * 1024 });
}
