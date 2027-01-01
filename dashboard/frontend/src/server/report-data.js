/**
 * What a report says of a player, a club or a match (the /rapport page, its six images and
 * its technical version): read from the API, built here once. The builders are pure; the
 * loader reads the API on the server (the proxy's origin).
 */
import { API_ORIGIN } from "../api-origin.js";
import { edgeKeyHeaders } from "./api-edge-key.js";
import { upstreamFetch } from "./bun-proxy.js";
import { careerMoves } from "../services/career-moves.js";
import { publicProjection } from "../services/public-half.js";
import { reportImageUrl, reportUrl } from "../services/report-urls.js";
import { clubLeagues } from "../services/club-league.js";
import { clubMatchIndex } from "../services/club-competitions.js";
import { withoutResult } from "../services/fixtures.js";
import {
  previewChances,
  percentageLabel,
  lineupForecast,
  matchForecast,
} from "../services/cup-matches.js";
import { regulationMinute } from "../../../shared/inplay.js";
import {
  GRADE_SEASON_MINUTES,
  gradeOf as gradeFromZ,
  seasonGrade,
} from "../services/grades.js";
import {
  aggregateSeason,
  finishedAppearances,
  seasonMetric,
} from "../services/season-player.js";
import { mergeActorPages } from "../services/compact-reads.js";
import { SUPPORTED_LANGUAGES } from "../i18n/config.js";

const ID = {
  player: /^p_(?:[A-Za-z0-9]{6}|v\d{7})$/,
  club: /^t_(?:[A-Za-z0-9]{6}|v\d{7})$/,
  match: /^m_(?:[A-Za-z0-9]{6}|v\d{7})$/,
};
const SEASON = /^\d{4}\/\d{4}$/;
// The phases of play of a level (vega/level.py), named and ordered as on the player's page.
const PHASES = {
  creation: "player.family.creation",
  progression: "player.family.progression",
  finishing: "player.family.finishing",
  retention: "player.family.security",
  defence: "player.family.defending",
};

export function reportKind(id) {
  return Object.keys(ID).find((kind) => ID[kind].test(id || "")) || null;
}

/** The season in progress: from July, the one that starts that year. */
export function currentSeason(today = new Date()) {
  const year = today.getUTCFullYear();
  return today.getUTCMonth() >= 6
    ? `${year}/${year + 1}`
    : `${year - 1}/${year}`;
}

const num = (value) => (Number.isFinite(value) ? value : null);
const sum = (rows, key) =>
  rows.reduce((total, row) => total + (num(row[key]) ?? 0), 0);
const round = (value, digits = 1) =>
  value == null ? null : Math.round(value * 10 ** digits) / 10 ** digits;
const observedSum = (rows, key) =>
  rows.some((row) => num(row[key]) != null) ? sum(rows, key) : null;
export const gradeOf = (z) => (z == null ? null : round(gradeFromZ(z), 1));

function sideOf(match, teamId) {
  if (!match) return null;
  const home = match.home?.id === teamId;
  const own = home ? match.home : match.away,
    other = home ? match.away : match.home;
  const scored = num(own?.score),
    conceded = num(other?.score);
  const result =
    scored == null || conceded == null
      ? null
      : scored > conceded
        ? "V"
        : scored < conceded
          ? "D"
          : "N";
  return {
    home,
    opponent: {
      id: other?.id,
      name: other?.name,
      imageUrl: other?.imageUrl || null,
    },
    scored,
    conceded,
    result,
    xgFor: num(own?.xg),
    xgAgainst: num(other?.xg),
  };
}

function age(birth, today) {
  if (!birth) return null;
  const b = new Date(`${birth}T00:00:00Z`);
  let years = today.getUTCFullYear() - b.getUTCFullYear();
  if (
    today.getUTCMonth() < b.getUTCMonth() ||
    (today.getUTCMonth() === b.getUTCMonth() &&
      today.getUTCDate() < b.getUTCDate())
  )
    years -= 1;
  return years;
}

// Player ---------------------------------------------------------------------

export function buildPlayerReport(
  { id, requested = id, season, read, power, profile, values, transfers },
  today = new Date(),
) {
  const data = read?.data || {};
  const matches = new Map(clubMatchIndex(data).matches.map((m) => [m.id, m]));
  const apps = (data.appearances || [])
    .filter((a) => a.playerId === id && (a.minutes ?? 0) > 0)
    .map((a) => ({
      ...a,
      side: sideOf(matches.get(a.matchId), a.teamId),
      match: matches.get(a.matchId) || null,
    }))
    .sort((a, b) =>
      String(a.match?.date || "").localeCompare(String(b.match?.date || "")),
    );
  // The log keeps the match in progress. Season totals and best grades wait for its result.
  const played = aggregateSeason(finishedAppearances(data, apps), id);
  const metrics = (mode) =>
    Object.fromEntries(
      [
        "goals",
        "assists",
        "xg",
        "xa",
        "shots",
        "shotsOnTarget",
        "chancesCreated",
        "passesAccurate",
        "duelsWon",
        "duelsLost",
        "tackles",
        "interceptions",
        "dribbles",
      ].map((key) => [key, round(seasonMetric(played, key, mode).value, 2)]),
    );
  const last = apps.at(-1);
  const p = power?.player || null;
  const talents = p?.positions?.find(
    (row) => row.positionKey === p.positionKey,
  )?.talents;
  const person = profile?.data || {};
  const history = (values?.data?.history || []).filter(
    (v) => num(v.valueEur) != null && v.date,
  );
  const appearance = (a) => ({
    matchId: a.matchId,
    date: a.match?.date || a.date || null,
    league: a.league || a.match?.league || null,
    team: a.team,
    opponent: a.side?.opponent?.name || null,
    home: a.side?.home ?? null,
    result: a.side?.result || null,
    score:
      a.side && a.side.scored != null
        ? `${a.side.scored}-${a.side.conceded}`
        : null,
    minutes: a.minutes,
    grade: num(a.grade) == null ? null : round(a.grade, 1),
    gradeExact: num(a.grade),
    goals: a.goals ?? 0,
    assists: a.assists ?? 0,
    xg: num(a.xg),
    xa: num(a.xa),
    shots: a.shots ?? 0,
    shotsOnTarget: a.shotsOnTarget ?? 0,
    chancesCreated: a.chancesCreated ?? 0,
    passesAccurate: a.passesAccurate ?? null,
    duelsWon: a.duelsWon ?? null,
    touches: a.touches ?? null,
  });
  const graded = played.rows.filter(
    (a) => num(a.grade) != null && a.minutes >= GRADE_SEASON_MINUTES,
  );
  return {
    kind: "player",
    id: requested,
    season,
    generatedAt: today.toISOString(),
    title: person.name || last?.name || "Joueur",
    player: {
      name: person.name || null,
      imageUrl: person.image_url || null,
      country: person.country_code || null,
      age: age(person.birth_date, today),
      birthDate: person.birth_date || null,
      heightCm: person.height_cm ?? null,
      foot: person.preferred_foot || null,
      contractUntil: person.observed_contract_until || null,
      team: last
        ? { id: last.teamId, name: last.team, league: last.league }
        : null,
      position: p?.position || null,
    },
    power: p
      ? {
          score: num(p.score),
          rank: p.rank ?? null,
          roleRank: p.roleRank ?? p.positionRank ?? null,
          roleCount: p.roleCount ?? p.positionCount ?? null,
          provisional: Boolean(p.provisional),
          // His gap to the average player of the position he is ranked in, in standard deviations; a goalkeeper has none.
          phases: Object.entries(PHASES)
            .map(([key, label]) => ({ key, label, value: num(talents?.[key]) }))
            .filter((phase) => phase.value != null),
        }
      : null,
    seasonStats: {
      matches: played.matches,
      minutes: played.minutes,
      starts: played.rows.filter((a) => a.starter === true && a.minutes >= 60)
        .length,
      grade: round(played.grade),
      graded: played.gradeCount,
      totals: metrics("total"),
      per90: metrics("per90"),
    },
    appearances: apps.map(appearance),
    last: apps.slice(-10).map(appearance),
    best: [...graded]
      .sort((a, b) => b.grade - a.grade)
      .slice(0, 3)
      .map(appearance),
    values: {
      current: history.at(-1) || null,
      history: history.map((v) => ({ date: v.date, valueEur: v.valueEur })),
      source: values?.data?.source || null,
      // The clubs he joined, drawn on the curve as the player page does (career-moves.js).
      clubs: careerMoves(
        [...history].sort((a, b) => a.date.localeCompare(b.date)),
        transfers?.data?.transfers ?? null,
      ).curve.map((move) => ({
        at: move.at,
        name: move.club.name,
        imageUrl: move.club.image_url || null,
      })),
    },
  };
}

// Club -----------------------------------------------------------------------

/** The league of the club's page (clubLeagues), or the first competition of a season without a match yet. */
const reportLeague = (data, id) =>
  clubLeagues(data || {}, id).league || data?.competitions?.[0] || null;

export function buildClubReport(
  { id, requested = id, season, read, clubs, projection },
  today = new Date(),
) {
  const data = read?.data || {};
  const team = (data.teams || []).find((t) => t.id === id) || null;
  const played = (clubMatchIndex(data).byClub.get(id) || [])
    .filter((m) => m.status === "finished")
    .map((m) => ({
      ...sideOf(m, id),
      id: m.id,
      date: m.date,
      league: m.league,
      leagueId: m.leagueId,
    }))
    .sort((a, b) => String(a.date).localeCompare(String(b.date)));
  const record = {
    matches: played.length,
    wins: played.filter((m) => m.result === "V").length,
    draws: played.filter((m) => m.result === "N").length,
    losses: played.filter((m) => m.result === "D").length,
    goalsFor: sum(played, "scored"),
    goalsAgainst: sum(played, "conceded"),
    xgFor: round(observedSum(played, "xgFor"), 1),
    xgAgainst: round(observedSum(played, "xgAgainst"), 1),
  };
  // The club's players: their season with it (grades of 20 minutes or more, as the site).
  const byPlayer = new Map();
  for (const a of finishedAppearances(data)) {
    if (a.teamId !== id || !(a.minutes > 0)) continue;
    if (!byPlayer.has(a.playerId)) byPlayer.set(a.playerId, []);
    byPlayer.get(a.playerId).push(a);
  }
  const players = [...byPlayer.entries()]
    .map(([playerId, apps]) => {
      const { grade, count } = seasonGrade(apps);
      return {
        id: playerId,
        name: apps[0].name || apps[0].playerName || null,
        imageUrl: apps.find((a) => a.imageUrl)?.imageUrl || null,
        matches: apps.length,
        minutes: sum(apps, "minutes"),
        goals: sum(apps, "goals"),
        assists: sum(apps, "assists"),
        xg: round(observedSum(apps, "xg"), 2),
        xa: round(observedSum(apps, "xa"), 2),
        grade: round(grade),
        graded: count,
      };
    })
    .sort((a, b) => b.minutes - a.minutes);
  const regular = Math.max(270, 0.3 * (players[0]?.minutes || 0));
  const top = players
    .filter((p) => p.grade != null && p.minutes >= regular)
    .sort((a, b) => b.grade - a.grade)
    .slice(0, 5);
  const ranked = (clubs?.rows || []).find((r) => r.teamId === id) || null;
  // The league projection: its row of the club, and where the table stands.
  const rows = publicProjection(projection)?.teams || [];
  const own = rows.find((r) => r.id === id) || null;
  let outlook = null;
  if (own) {
    // The projection has no result tiebreakers. Name orders tied rows for display only.
    const table = [...rows].sort(
      (a, b) =>
        b.points - a.points ||
        (a.name || a.id).localeCompare(b.name || b.id, "fr"),
    );
    const rankedByPoints = table.every(
      (r) =>
        Number.isFinite(r.points) && (r === own || r.points !== own.points),
    );
    // The season ends the projection simulated: its own count, unknown where a response does not give it.
    const replays = projection.model?.replays;
    outlook = {
      league: projection.competition,
      replays: Number.isInteger(replays) && replays > 0 ? replays : null,
      played: own.played,
      points: own.points,
      projectedPoints: round(own.projectedPoints, 1),
      position: rankedByPoints ? table.indexOf(own) + 1 : null,
      teams: rows.length,
      // The page is open to all: the chances of each place are the plan's (public-half.js).
      place: own.place ?? null,
      table: table.map((r) => ({
        id: r.id,
        name: r.name,
        played: r.played,
        points: r.points,
        projectedPoints: round(r.projectedPoints, 1),
      })),
    };
  }
  const upcoming = (data.fixtures || [])
    .filter(
      (f) =>
        f.status === "not_started" &&
        !withoutResult(f, today) &&
        (f.home_team?.id === id || f.away_team?.id === id),
    )
    .sort((a, b) =>
      String(a.time_utc || a.date).localeCompare(String(b.time_utc || b.date)),
    )
    .slice(0, 3)
    .map((f) => {
      const home = f.home_team?.id === id,
        // The club read gives each match to come its forecast, null without one (GH139).
        forecast = f.forecast || null;
      const labels = reportPercentages(forecast);
      const p = (side) =>
        num(forecast?.[side]) == null ? null : round(forecast[side] * 100, 0);
      return {
        id: f.id,
        date: f.date,
        league: f.league?.name || null,
        home,
        opponent: home ? f.away_team?.name : f.home_team?.name,
        opponentImageUrl:
          (home ? f.away_team?.image_url : f.home_team?.image_url) || null,
        labels: labels && {
          win: home ? labels.home : labels.away,
          draw: labels.draw,
          loss: home ? labels.away : labels.home,
        },
        win: p(home ? "home" : "away"),
        draw: p("draw"),
        loss: p(home ? "away" : "home"),
      };
    });
  return {
    kind: "club",
    id: requested,
    season,
    generatedAt: today.toISOString(),
    title: team?.name || "Club",
    club: {
      name: team?.name || null,
      imageUrl: team?.imageUrl || null,
      country: team?.country || null,
      league: reportLeague(data, id)?.name || null,
    },
    power: ranked
      ? {
          score: num(ranked.score),
          rank: ranked.rank,
          elo: round(ranked.elo, 0),
          eloChange: round(ranked.eloChange, 0),
          of: clubs.rows.length,
        }
      : null,
    record,
    form: played.slice(-10),
    matches: played,
    players,
    top,
    outlook,
    upcoming,
  };
}

// Match ----------------------------------------------------------------------

const STAT_KEYS = [
  ["expected_goals", "xG", "decimal"],
  ["total_shots", "Tirs", "integer"],
  ["ShotsOnTarget", "Tirs cadrés", "integer"],
  ["big_chance", "Grosses occasions", "integer"],
  ["BallPossesion", "Possession", "percent"],
  ["accurate_passes", "Passes réussies", "integer"],
  ["touches_opp_box", "Touches dans la surface", "integer"],
  ["corners", "Corners", "integer"],
  ["keeper_saves", "Arrêts", "integer"],
  ["fouls", "Fautes", "integer"],
  ["yellow_cards", "Cartons jaunes", "integer"],
  ["red_cards", "Cartons rouges", "integer"],
];

function statValue(text) {
  const match = String(text ?? "").match(/^-?\d+(?:\.\d+)?/);
  return match ? Number(match[0]) : null;
}

// Keep the report's numeric percentages for data clients. Round the three labels together before losing precision.
function reportPercentages(input) {
  const chances = matchForecast(input);
  if (!chances) return null;
  const [home, draw, away] = previewChances(chances).map(percentageLabel);
  return { home, draw, away };
}

export function buildMatchReport(
  { id, match, stats, grades, live, forecast },
  today = new Date(),
) {
  const m = match?.data || {};
  const all = (stats?.data?.periods || []).find((p) => p.period === "All");
  const items = new Map();
  for (const group of all?.groups || [])
    for (const item of group.items || [])
      if (!items.has(item.key)) items.set(item.key, item);
  const table = STAT_KEYS.filter(([key]) => items.has(key)).map(
    ([key, label, format]) => {
      const item = items.get(key);
      return {
        key,
        label,
        format,
        home: statValue(item.home),
        away: statValue(item.away),
        homeText: item.home,
        awayText: item.away,
      };
    },
  );
  const rows = (grades?.grades || []).map((g) => {
    const grade = num(g.grade),
      exact = num(g.gradeExact);
    const row = {
      id: g.playerId,
      teamId: g.teamId,
      name: g.name,
      imageUrl: g.imageUrl || null,
      team: g.team,
      position: g.position,
      minutes: g.minutes,
      goals: g.goals ?? 0,
      assists: g.assists ?? 0,
      grade,
      rank: g.rank,
    };
    if (Object.hasOwn(g, "gradeExact")) {
      row.gradeExact =
        grade != null &&
        exact != null &&
        exact >= 0 &&
        exact <= 100 &&
        round(exact) === grade
          ? exact
          : null;
    }
    return row;
  });
  const best = (teamId) =>
    rows
      .filter((r) => r.teamId === teamId && r.grade != null)
      .sort((a, b) => b.grade - a.grade)
      .slice(0, 3);
  const points = (live?.points || []).map((p) => ({
    minute: p.minute,
    home: num(p.home),
    draw: num(p.draw),
    away: num(p.away),
  }));
  const before = points[0] || lineupForecast(forecast) || forecast?.forecast;
  const running =
    (live?.status || m.status) === "in_play" &&
    !live?.extraTime &&
    !live?.shootout;
  const pct = (x) => (x == null ? null : round(x * 100, 0));
  const hasScore =
    Number.isFinite(m.score_home) && Number.isFinite(m.score_away);
  const homeId = m.home_team?.id,
    awayId = m.away_team?.id;
  const xg = table.find((s) => s.key === "expected_goals");
  return {
    kind: "match",
    id,
    generatedAt: today.toISOString(),
    title: `${m.home_team?.name || "?"} – ${m.away_team?.name || "?"}`,
    match: {
      date: m.date || null,
      time: m.time_utc || null,
      status: m.status || null,
      league: m.league?.name || null,
      round: m.round_name || null,
      stadium: m.stadium || null,
      referee: m.referee || null,
      home: {
        id: homeId,
        name: m.home_team?.name || null,
        imageUrl: m.home_team?.image_url || null,
        score: hasScore ? m.score_home : null,
      },
      away: {
        id: awayId,
        name: m.away_team?.name || null,
        imageUrl: m.away_team?.image_url || null,
        score: hasScore ? m.score_away : null,
      },
    },
    stats: table,
    xg: xg ? { home: xg.home, away: xg.away } : null,
    grades: rows,
    best: { home: best(homeId), away: best(awayId) },
    playerOfMatch:
      [...rows]
        .filter((r) => r.grade != null)
        .sort((a, b) => b.grade - a.grade)[0] || null,
    labels: reportPercentages(before),
    before: before
      ? {
          home: pct(before.home),
          draw: pct(before.draw),
          away: pct(before.away),
        }
      : null,
    timeline: points,
    events: (live?.events || []).map((e) => ({
      minute: e.minute,
      added: e.added || 0,
      plotMinute: running ? regulationMinute(e.minute, e.added) : e.minute,
      kind: e.kind,
      side: e.side,
    })),
  };
}

// Loading ----------------------------------------------------------------------

function apiOrigin() {
  return (
    process.env.ORION_API_ORIGIN ||
    (process.env.NODE_ENV === "development"
      ? "http://127.0.0.1:8765"
      : API_ORIGIN)
  );
}

/** A read of the API: its JSON, or null when it has nothing (404); anything else throws. It holds
 * one of the proxy's four upstream permits (bun-proxy.js), waiting for one within its timeout, and
 * keeps the site's edge key: the server reads for every visitor from a few shared addresses. */
export async function apiGet(
  path,
  params = {},
  { fetchImpl = fetch, timeout = 15000 } = {},
) {
  const url = new URL(path, apiOrigin());
  for (const [key, value] of Object.entries(params))
    if (value != null) url.searchParams.set(key, value);
  const response = await upstreamFetch(
    url,
    {
      method: "GET",
      headers: { Accept: "application/json", ...edgeKeyHeaders() },
      signal: AbortSignal.timeout(timeout),
    },
    fetchImpl,
  );
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(`API ${response.status} ${path}`);
  return response.json();
}

// The query of each route, its parameters in the order the site writes them (services/reports.js).
const QUERY = {
  report: ["id", "season"],
  image: ["id", "n", "season", "lang"],
};

/** A report route's query as the site writes it (services/reports.js), or null (400): a parameter
 * the site does not send, one given twice or out of order, a value spelled otherwise (another
 * encoding: each spelling would be a new copy in the CDN's cache), an image's n other than 1 to 6,
 * a language other than the site's eight. Whether the id and the season exist is the loader's to
 * say (404). */
export function reportQuery(url, route) {
  const order = QUERY[route];
  if (!order) return null;
  let last = -1;
  for (const key of url.searchParams.keys()) {
    const at = order.indexOf(key);
    if (at <= last) return null;
    last = at;
  }
  const id = url.searchParams.get("id") ?? "",
    season = url.searchParams.get("season");
  if (route === "report")
    return written(url, reportUrl(id, season)) ? { id, season } : null;
  const n = url.searchParams.get("n") ?? "",
    lang = url.searchParams.get("lang");
  if (
    !/^[1-6]$/.test(n) ||
    (lang !== null && !SUPPORTED_LANGUAGES.includes(lang))
  )
    return null;
  return written(url, reportImageUrl(id, Number(n), season, lang))
    ? { id, n: Number(n), season, lang }
    : null;
}

// The site writes a season's slash %2F (URLSearchParams); a link written by hand may keep it whole.
function written(url, address) {
  const search = address.slice(address.indexOf("?"));
  return url.search === search || url.search === search.replace("%2F", "/");
}

/** The seasons the site publishes (the manifest's), read at most every ten minutes per process and
 * reader. A manifest without any is not kept: the next report asks again. */
const SEASONS_TTL_MS = 10 * 60_000;
const seasonsRead = new WeakMap();
export function publishedSeasons(get = apiGet, now = Date.now()) {
  const kept = seasonsRead.get(get);
  if (kept && now - kept.at < SEASONS_TTL_MS) return kept.seasons;
  const seasons = Promise.resolve(get("/api/dashboard/manifest")).then(
    (manifest) => {
      const ids = new Set(
        (manifest?.seasons || [])
          .map((entry) => entry?.id)
          .filter((id) => SEASON.test(id || "")),
      );
      if (!ids.size) throw new Error("API manifest without seasons");
      return ids;
    },
  );
  seasonsRead.set(get, { at: now, seasons });
  seasons.catch(() => {
    if (seasonsRead.get(get)?.seasons === seasons) seasonsRead.delete(get);
  });
  return seasons;
}

// The read of each kind that says whether the entity exists: one row, and a 404 the API's CDN keeps
// a minute for an id it does not know. Nothing heavier is read before it.
const ENTITY = {
  player: (id) => `/api/players/${id}`,
  club: (id) => `/api/teams/${id}`,
  match: (id) => `/api/matches/${id}`,
};

/** The actor's own version fences the remaining pages, or its publication on older reads. */
async function reportRead(get, path, query) {
  const first = await get(path, query);
  if (!(first?.pagination?.pages > 1)) return first;
  const { pages, total, generation } = first.pagination;
  const version = first.meta?.version;
  if (!(version || generation) || !Number.isInteger(pages) || pages > total)
    throw new Error("Invalid report pagination");
  const parts = [first.data];
  for (let page = 2; page <= pages; page++) {
    const result = await get(path, {
      ...query,
      page,
      ...(version ? { v: version } : { generation }),
    });
    const cursor = result?.pagination;
    if (
      cursor?.page !== page ||
      cursor.pages !== pages ||
      cursor.total !== total ||
      (version
        ? result.meta?.version !== version
        : cursor.generation !== generation)
    )
      throw new Error("Inconsistent report publication");
    parts.push(result.data);
  }
  const data = mergeActorPages(
    { pages: parts, meta: first.meta },
    {},
    query.season,
  );
  if (
    new Set([...data.matches, ...data.fixtures].map((m) => m.id)).size !== total
  )
    throw new Error("Incomplete report season");
  return { data };
}

/** A report, or null (404) for an id of no kind, a season the site does not publish or an entity the
 * API does not know: the season is checked first, then the entity is read, and only then the rest.
 * A part that cannot be read is left out, and `missed` is told. */
export async function loadReport(
  requested,
  { season = null, get = apiGet, today = new Date(), missed = () => {} } = {},
) {
  const quiet = (promise) =>
    promise.catch(() => {
      missed();
      return null;
    });
  const kind = reportKind(requested);
  if (!kind) return null;
  let s = currentSeason(today);
  if (season != null) {
    if (!SEASON.test(season) || !(await publishedSeasons(get)).has(season))
      return null;
    s = season;
  }
  const entity = await get(ENTITY[kind](requested));
  if (!entity) return null;
  // Old links resolve through the profile. Keep their URL on the report and its images.
  const id = kind === "match" ? requested : entity.data?.id || requested;
  if (kind === "player") {
    const [read, power, values, transfers] = await Promise.all([
      reportRead(get, "/api/read/player", {
        season: s,
        player: id,
        leagues: "all",
        detail: "summary",
        limit: "100",
      }),
      quiet(get("/api/rankings/level/player", { season: s, player: id })),
      quiet(get("/api/player-market-values", { id })),
      quiet(get(`/api/players/${id}/transfers`)),
    ]);
    if (!read) return null;
    return buildPlayerReport(
      {
        id,
        requested,
        season: s,
        read,
        power,
        profile: entity,
        values,
        transfers,
      },
      today,
    );
  }
  if (kind === "club") {
    const [read, clubs] = await Promise.all([
      reportRead(get, "/api/read/club", {
        season: s,
        team: id,
        leagues: "all",
        // The light form of the players' matches: all the report reads, half the weight.
        detail: "preview",
        include: "appearances",
        limit: "100",
      }),
      quiet(
        get("/api/rankings/power", { kind: "clubs", season: s, limit: "200" }),
      ),
    ]);
    if (!read) return null;
    const league = reportLeague(read.data, id);
    const projection = league
      ? await quiet(
          get("/api/forecasts/season", { competition: league.id, season: s }),
        )
      : null;
    return buildClubReport(
      { id, requested, season: s, read, clubs, projection },
      today,
    );
  }
  const [stats, grades, live] = await Promise.all([
    quiet(get(`/api/matches/${id}/stats`)),
    quiet(get("/api/rankings/match", { match: id })),
    quiet(get("/api/forecasts/live", { match: id })),
  ]);
  const forecast = live?.points?.length
    ? null
    : await quiet(get("/api/forecasts/match", { match: id }));
  return buildMatchReport(
    { id, match: entity, stats, grades, live, forecast },
    today,
  );
}

/** The report as the page and its six images share it: the page always has it made (`fresh`), and it is kept a minute in this
 * process for the images, where each used to read the whole of it again. Only a whole report is kept: a 404, a failure or a
 * report without one of its parts is asked again. Whoever was waiting for a read that fails makes their own, unless it
 * already waited for the API's time-out (FAILURE_MODES_REPORT.md, RS-1 to RS-6). */
const KEPT_MS = 60_000,
  KEPT_MOST = 30;
const kept = new Map();
export async function sharedReport(
  id,
  { season = null, fresh = false, now = Date.now, load = loadReport } = {},
) {
  const key = `${id} ${season || ""}`,
    held = kept.get(key);
  if (!fresh && held && now() - held.at < KEPT_MS) {
    try {
      return await held.report;
    } catch (error) {
      if (error?.name === "TimeoutError") throw error;
      return load(id, { season });
    }
  }
  let whole = true;
  const missed = () => {
    whole = false;
  };
  const entry = { at: now(), report: load(id, { season, missed }) },
    forget = () => {
      if (kept.get(key) === entry) kept.delete(key);
    };
  kept.delete(key);
  if (kept.size >= KEPT_MOST) kept.delete(kept.keys().next().value);
  kept.set(key, entry);
  entry.report.then((report) => {
    if (!report || !whole) forget();
  }, forget);
  return entry.report;
}
