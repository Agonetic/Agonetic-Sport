/**
 * An invented league of six clubs halfway through, and one transfer, in the shapes the read API answers: what « et si »
 * is asked of (tools/scenarios.mjs, tools/transfers.mjs). The published projection is our replay's own, a little moved, as
 * two calculations of the same season are: against the real ones, FAILURE_MODES.md section 9 (X1).
 */
import { replaySeason, seasonStart } from "../../src/tools/replay.mjs";

export const LEAGUE = { id: "l_bundes", name: "Bundesliga", country: "GER" };
const NAMES = ["Aue", "Bonn", "Celle", "Dessau", "Emden", "Fulda"];
export const CLUBS = NAMES.map((name, i) => ({ id: `t_whatf${i + 1}`, name, imageUrl: "https://cdn.test/INTERDIT.webp" }));
const LEVEL = [0.35, 0.2, 0.05, -0.05, -0.2, -0.35];
const PLAYED = 15;

/** Both legs of the thirty matches, by rounds of three. */
function calendar() {
  const rounds = [];
  const ring = [0, 1, 2, 3, 4, 5];
  for (let r = 0; r < 5; r++) {
    rounds.push([[ring[0], ring[5]], [ring[1], ring[4]], [ring[2], ring[3]]].map(([h, a]) => (r % 2 ? [a, h] : [h, a])));
    ring.splice(1, 0, ring.pop());
  }
  return [...rounds, ...rounds.map((games) => games.map(([h, a]) => [a, h]))].flat();
}
const day = (i) => new Date(Date.UTC(2026, 9, 3 + 7 * Math.floor(i / 3))).toISOString().slice(0, 10);
const side = (i) => ({ id: CLUBS[i].id, name: CLUBS[i].name, image_url: CLUBS[i].imageUrl });

export const MATCHES = calendar().map(([h, a], i) => {
  const rates = { home: 1.5 * Math.exp(LEVEL[h] - LEVEL[a]), away: 1.2 * Math.exp(LEVEL[a] - LEVEL[h]) };
  const isPlayed = i < PLAYED;
  return {
    id: `m_whtf${String(i).padStart(2, "0")}`,
    season: "2026/2027",
    date: day(i),
    time_utc: `${day(i)}T14:30:00Z`,
    status: isPlayed ? "finished" : "not_started",
    round_name: isPlayed ? String(Math.floor(i / 3) + 1) : null,
    has_playoff: isPlayed ? false : null,
    home_team: side(h),
    away_team: side(a),
    league: LEAGUE,
    score_home: isPlayed ? Math.round(rates.home) : null,
    score_away: isPlayed ? Math.round(rates.away) : null,
    odds: { home: "INTERDIT" },
    ...(!isPlayed && { rates, forecast: { home: 0.5, draw: 0.2, away: 0.3 } }),
  };
});

export const startOf = (rows = MATCHES) =>
  seasonStart(rows.map((m) => ({ id: m.id, date: m.date, status: m.status, rates: m.rates, home: { id: m.home_team.id, score: m.score_home }, away: { id: m.away_team.id, score: m.score_away } })));

export function withResults(count) {
  const scores = [[0, 1], [0, 2], [1, 1], [1, 0], [1, 1], [2, 0], [0, 1], [1, 1], [2, 0], [1, 1], [0, 2], [1, 1]];
  return MATCHES.map((m, i) => {
    const score = i - PLAYED < count && scores[i - PLAYED];
    return score ? { ...m, status: "finished", score_home: score[0], score_away: score[1] } : m;
  });
}

export function projectionOf(rows, offset = 0, seed = 5) {
  const start = startOf(rows);
  const { before } = replaySeason(start, { seed });
  return {
    season: "2026/2027",
    model: { version: "forecast-v4" },
    teams: CLUBS.map(({ id, name, imageUrl }) => {
      const i = start.index.get(id);
      const { points, places } = before.get(id);
      const next = start.left[i] ? { matches: Math.min(start.left[i], 5) } : null;
      return { id, name, imageUrl, played: start.played[i], points: start.points[i], next, projectedPoints: Math.round(points * 10) / 10 + offset, place: places.indexOf(Math.max(...places)) + 1, places };
    }).sort((a, b) => b.projectedPoints - a.projectedPoints),
  };
}
export const PROJECTION = projectionOf(MATCHES, 0.1);

/** Two strikers a club, a keeper, and one of another role. */
const ROSTERS = Object.fromEntries(
  CLUBS.map(({ id, name }, i) => [
    id,
    [["A", "Attaquant", 1200], ["B", "Attaquant", 500], ["G", "Gardien", 1300], ["D", "Défenseur", 1250]].map(([letter, position, minutes]) => ({
      id: `p_wtf${i + 1}${letter}0`,
      name: `${letter}. ${name}`,
      position,
      team: name,
      imageUrl: "https://cdn.test/INTERDIT.webp",
      marketValue: "INTERDIT",
      profile: { minutes, marketValue: "INTERDIT" },
    })),
  ]),
);
/** A striker of the first club is worth more than one of the last; a second one, less than the first. */
const worthOf = (id) => (/^p_wtf\d[AB]0$/.test(id) ? 7 - Number(id[5]) - (id[6] === "B" ? 3 : 0) : null);
const eloOf = (out, into) => 4 * (worthOf(into) - worthOf(out));
const teamOf = (id) => CLUBS[Number(id[5]) - 1];

function swap(q) {
  const out = q.get("out");
  const estimate = (into) => (worthOf(out) === null || worthOf(into) === null ? null : { elo: eloOf(out, into), pointsPerMatch: eloOf(out, into) / 400, pointsPerSeason: eloOf(out, into) / 80 });
  if (q.has("candidates"))
    return { swaps: q.get("candidates").split(",").map((id) => (estimate(id) ? { in: { id }, estimate: { pointsPerSeason: estimate(id).pointsPerSeason } } : { in: { id }, reason: "role" })), sheets: [{ id: out, market_value_eur: "INTERDIT" }] };
  return { club: teamOf(out), out: { id: out }, in: { id: q.get("in"), team: teamOf(q.get("in")) }, estimate: estimate(q.get("in")), model: { eloPerUnit: 90, error: 12 } };
}

const SIGNING = {
  player: { id: "p_wtf5A0", name: "A. Emden", role: "striker", share: 80, price: 37, team: CLUBS[4] },
  stats: ["goals", "shots"],
  now: [0.41, 2.5],
  clubs: CLUBS.filter((_, i) => i !== 4).map((c, i) => ({ id: c.id, name: c.name, league: LEAGUE.id, z: i / 2 - 1, to: [[0.35, 0.2, 0.5], [2.2, 1.5, 3]] })),
  best: CLUBS[5].id,
  fee: [0, 0.3, 0],
};

const isLeague = (q) => (q.get("competition") ?? q.get("league")) === LEAGUE.id;
/** What this season adds to the answers of fixtures/api.mjs, or undefined when the read is not about it. */
export const SEASON_ANSWERS = {
  "/api/forecasts/season": (q) => {
    if (!isLeague(q)) return undefined;
    return q.get("depth") === "full" ? PROJECTION : { ...PROJECTION, teams: PROJECTION.teams.map(({ places: _, ...t }) => t) };
  },
  "/api/fixtures": (q) => (isLeague(q) ? { data: { matches: MATCHES }, pagination: { nextCursor: null } } : undefined),
  "/api/standings": (q) => (isLeague(q) ? { season: "2026/2027", source: "SportScore", tables: [] } : undefined),
  "/api/read/clubs": (q) => {
    const found = CLUBS.filter((c) => c.name.toLowerCase() === q.get("q")?.toLowerCase());
    return found.length ? { data: { clubs: found.map((c) => ({ ...c, league: LEAGUE.name, power: { rank: 40 } })) } } : undefined;
  },
  "/api/read/club": (q) => {
    if (!CLUBS.some((c) => c.id === q.get("team"))) return undefined;
    const own = MATCHES.filter((m) => [m.home_team.id, m.away_team.id].includes(q.get("team")));
    return { data: { teams: CLUBS, competitions: [LEAGUE], fixtures: own, matches: [] } };
  },
  "/api/read/players": (q) => (ROSTERS[q.get("playedFor")] ? { data: { players: ROSTERS[q.get("playedFor")] }, pagination: { total: 4 } } : undefined),
  "/api/read/player": (q) => {
    if (!q.get("player")?.startsWith("p_wtf")) return undefined;
    const { id: teamId, name: team } = teamOf(q.get("player"));
    const club = { matchId: MATCHES[0].id, date: "2026-10-03", team, teamId, minutes: 90 };
    const nation = { matchId: "m_nation", date: "2026-11-15", team: "Germany", teamId: "t_german", minutes: 90 };
    // As in the player read, only the full detail distinguishes a national team.
    if (q.get("detail") === "full") nation.teamIsNational = true;
    return { data: { fixtures: [MATCHES[0]], appearances: [club, nation], matches: [] } };
  },
  "/api/forecasts/swap": swap,
  "/api/forecasts/signing": (q) => (q.get("player") === SIGNING.player.id ? SIGNING : { player: null, ideas: [] }),
};
