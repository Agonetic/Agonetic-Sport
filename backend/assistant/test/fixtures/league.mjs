// A whole championship of six clubs, each meeting the others twice, with both sides' statistics and every goal among the
// shots. « Paris » is given the defence of someone in trouble: average shots, better chances conceded, a keeper who lets in.
const FORBIDDEN = "INTERDIT";
export const CLUBS = [
  { id: "t_aaaaa1", name: "Paris" },
  { id: "t_aaaaa2", name: "Lyon" },
  { id: "t_aaaaa3", name: "Lille" },
  { id: "t_aaaa10", name: "Metz" },
  { id: "t_aaaa11", name: "Nantes" },
  { id: "t_aaaa12", name: "Rennes" },
];
export const LEAGUE = { id: "l_3FJFUl", name: "Ligue 1", country: "FRA" };
const KEYS = { xg: "expected_goals", npxg: "expected_goals_non_penalty", open: "expected_goals_open_play", set: "expected_goals_set_play", xgot: "expected_goals_on_target", shots: "total_shots", sot: "ShotsOnTarget", red: "red_cards", possession: "BallPossesion" };

/** A side's figures against `other`: shots 12, 0.1 each, but 0.2 against Paris, where one in three is a penalty.
 * Its xG on target leaves the penalty out, as the source gives it: the side carries it apart (`penaltyXgot`). */
const chances = (other) => (other === CLUBS[0].id ? { shots: 12, sot: 5, xg: 2.4, npxg: 1.6, open: 1.4, set: 0.2, xgot: 1.45, penaltyXgot: 0.75, red: 0, possession: 50 } : { shots: 12, sot: 4, xg: 1.2, npxg: 1.2, open: 0.9, set: 0.3, xgot: 1.3, penaltyXgot: 0, red: 0, possession: 50 });

let matches;
/** Every match, home and away: Paris concedes 3 at home and away, once by its own hand; the others 1. */
export function championship() {
  if (matches) return matches;
  matches = [];
  for (const home of CLUBS)
    for (const away of CLUBS) {
      if (home === away) continue;
      const n = matches.length, day = new Date(Date.UTC(2026, 7, 15 + n * 4)).toISOString();
      const goals = (against) => (against === CLUBS[0] ? 3 : 1);
      const isOwn = n === 0;
      const [h, a] = [chances(away.id), chances(home.id)];
      const side = (team, score, own, { penaltyXgot }) => ({ ...team, imageUrl: FORBIDDEN, score, ownGoalsFor: own, penaltyXgot, xg: 1, coach: team === CLUBS[0] && n > 20 ? "Nouveau" : `Coach ${team.name}`, formation: "433" });
      const shot = (team, i, extra) => ({ id: `${n}-${team.id}-${i}`, teamId: team.id, isGoal: true, isOwnGoal: false, period: i ? "second_half" : "first_half", minute: i ? 80 + i : 20, situation: i === 2 ? "penalty" : i ? "from_corner" : "regular_play", playerName: "Buteur", ...extra });
      const shots = [...Array.from({ length: goals(home) }, (_, i) => shot(away, i)), ...Array.from({ length: goals(away) }, (_, i) => shot(home, i))];
      // The first match's first goal against Paris is its own.
      if (isOwn) shots[0] = shot(home, 0, { isGoal: false, isOwnGoal: true });
      matches.push({
        id: `m_lea${String(n).padStart(3, "0")}`, leagueId: LEAGUE.id, league: LEAGUE.name, date: day.slice(0, 10), timeUtc: day, status: "finished", roundName: String(1 + n), hasPlayoff: false,
        home: side(home, goals(away), 0, h), away: side(away, goals(home), isOwn ? 1 : 0, a),
        outcome: [0.4, 0.3, 0.3], coverage: { teamStatsReliable: true }, shots,
        stats: Object.entries(KEYS).map(([name, key]) => ({ key, home: h[name], away: a[name], format: "double" })),
      });
    }
  return matches;
}
const pageOf = (rows) => ({ data: { fixtures: rows.map(({ id }) => ({ id })), matches: rows, teams: CLUBS, competitions: [LEAGUE], appearances: [] }, pagination: { page: 1, limit: 100, total: rows.length, pages: 1 } });
export const leagueRead = () => pageOf(championship().map((m) => ({ ...m, shots: [] })));
export const clubRead = (q) => pageOf(championship().filter((m) => [m.home.id, m.away.id].includes(q.get("team"))).map((m) => (q.get("include") === "shots" ? m : { ...m, shots: [] })));
