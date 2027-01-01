/**
 * A match to come and the season of its two clubs, in the read API's real shapes and with invented figures: what a
 * dossier is made from (src/dossier/facts.mjs). `INTERDIT` marks what a dossier must never hold.
 */
export const MATCH = "m_next01";
export const FORBIDDEN = "INTERDIT";
const HOME = { id: "t_homeA1", name: "Stade Brestois 29" },
  AWAY = { id: "t_awayB2", name: "Olympique de Marseille" },
  OTHER = { id: "t_otherC", name: "OGC Nice" };
const LIGUE = { id: "l_3FJFUl", name: "Ligue 1" };
const day = (n) => new Date(Date.UTC(2026, 10, 1 + n * 7)).toISOString().slice(0, 10);

/** Six played matches of a club, the last one won 2-1 at home and so on; the third went to a shootout. */
const played = (club, prefix, xg) =>
  Array.from({ length: 6 }, (_, i) => {
    const isHome = i % 2 === 1;
    const own = { ...club, score: 2, xg },
      opponent = { ...OTHER, score: 1, xg: 0.8 };
    return { id: `m_${prefix}000${i}`, date: day(i), time: `${day(i)}T19:45:00Z`, league: LIGUE.name, leagueId: LIGUE.id, season: "2026/2027", status: "finished", home: isHome ? own : opponent, away: isHome ? opponent : own };
  });
const MATCHES = { [HOME.id]: played(HOME, "ho", 1.4), [AWAY.id]: played(AWAY, "aw", 2.2) };
const squad = (club, prefix) => ["Buteur", "Passeur", "Patron", "Blessé"].map((name, i) => ({ id: `p_${prefix}000${i}`, name: `${name} ${club.name.split(" ").at(-1)}` }));
const SQUADS = { [HOME.id]: squad(HOME, "ho"), [AWAY.id]: squad(AWAY, "aw") };
const appearances = (id) =>
  MATCHES[id].flatMap((m) => SQUADS[id].map((p, i) => ({ playerId: p.id, matchId: m.id, teamId: id, name: p.name, date: m.date, league: LIGUE.name, minutes: 90, starter: true, goals: i === 0 ? 1 : 0, assists: i === 1 ? 1 : 0, grade: 50 + i, gradeZ: i / 10 })));

const shot = (team, name, over = {}) => ({ team_id: team, x: 95, y: 34, expected_goals: 0.25, event_type: "AttemptSaved", situation: "RegularPlay", is_own_goal: false, player: { id: "p_x", name }, ...over });
/** Each match: four shots of the club, two of them goals and one of these from afar, two conceded, and a shootout that counts for nothing. */
function shots(id) {
  const club = Object.keys(MATCHES).find((team) => MATCHES[team].some((m) => m.id === id));
  if (!club) return null;
  const [striker] = SQUADS[club];
  return {
    periods: [
      { period: "FirstHalf", shots: [shot(club, striker.name), shot(club, striker.name, { x: 75, event_type: "Goal", expected_goals: 0.05 }), shot(OTHER.id, "Autre")] },
      { period: "SecondHalf", shots: [shot(club, striker.name), shot(club, striker.name, { event_type: "Goal" }), shot(OTHER.id, "Autre", { event_type: "Goal" })] },
      { period: "Penalties", shots: Array.from({ length: 5 }, () => shot(club, "Tireur au but", { event_type: "Goal", situation: "Penalty", expected_goals: 0.79 })) },
    ],
  };
}
const insight = (toScorePct, assistPct, probableRole = "starter") => ({ toScorePct, assistPct, probableRole });

/** The answers, by path. `over`: some of them replaced, `null` for one the API does not have. */
export function answersOf(over = {}) {
  const next = { id: MATCH, date: "2026-12-20", time_utc: "2026-12-20T16:00:00Z", season: "2026/2027", round_name: "15", status: "not_started", stadium: "Stade Francis-Le Blé", league: LIGUE, home_team: HOME, away_team: AWAY, odds: { home: FORBIDDEN } };
  const names = (side) => SQUADS[side].map((p, i) => [p.id, insight([30, 10, 5, 60][i], [4, 15, 5, 20][i])]);
  return {
    [`/api/matches/${MATCH}`]: { data: next },
    "/api/forecasts/match": { forecast: { home: 0.335, draw: 0.265, away: 0.4 } },
    [`/api/matches/${MATCH}/preview`]: {
      data: {
        xpos: { home: { tablePos: 9, xpos: 3, xpts: 23.71, leagueSize: 18 }, away: { tablePos: 2, xpos: 9, xpts: 19.8, leagueSize: 18 } },
        players: Object.fromEntries([...names(HOME.id).map(([id, v]) => [`home:${id}`, v]), ...names(AWAY.id).map(([id, v]) => [`away:${id}`, v])]),
      },
    },
    "/api/standings": { season: "2026/2027", tables: [{ rows: [{ id: HOME.id, position: 9, points: 21, played: 14 }, { id: AWAY.id, position: 2, points: 26, played: 14 }] }] },
    "/api/read/club": ({ team }) => ({ data: { teams: [HOME, AWAY, OTHER].map((t) => ({ ...t })), matches: MATCHES[team], fixtures: [], appearances: appearances(team), competitions: [LIGUE] } }),
    [`/api/teams/${HOME.id}/absences`]: { data: { absences: [{ player: { id: SQUADS[HOME.id][3].id, name: SQUADS[HOME.id][3].name }, reason: FORBIDDEN, expectedReturn: null }] } },
    [`/api/teams/${AWAY.id}/absences`]: { data: { absences: [{ player: { id: SQUADS[AWAY.id][3].id, name: SQUADS[AWAY.id][3].name }, reason: FORBIDDEN, expectedReturn: "2027-02-01" }] } },
    "/api/fixtures": { data: { matches: [{ id: "m_met001", date: "2026-02-20", time_utc: "2026-02-20T19:45:00Z", status: "finished", home_team: HOME, away_team: AWAY, league: LIGUE, score_home: 2, score_away: 0 }] }, pagination: {} },
    ...over,
  };
}

/** A `read` on those answers, as src/tools/api.mjs gives it; `asked` holds each address. */
export function readerOf(refusal, over) {
  const answers = answersOf(over),
    asked = [];
  async function read(path, params = {}) {
    asked.push(`${path}?${new URLSearchParams(Object.entries(params).filter(([, v]) => v !== undefined).map(([k, v]) => [k, String(v)]))}`);
    const id = /^\/api\/matches\/(m_\w+)\/shots$/.exec(path)?.[1];
    const found = path in answers ? answers[path] : id ? shots(id) && { data: shots(id) } : null;
    if (!found) throw refusal();
    return structuredClone(typeof found === "function" ? found(params) : found);
  }
  return { read, asked };
}
