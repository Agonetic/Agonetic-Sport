import { tree } from "./render-tree.mjs";

/** Keep these replacements local to the scout, never its dependencies. */
export function clubScout(stubs, fallback) {
  const scout = {
    "../hooks/FootballContext.jsx": { useFootball: () => null },
    "../data-url.js": { apiUrl: (p) => p },
    ...stubs,
  };
  return tree({}, { from: { "services/club-scout.js": scout }, fallback })("services/club-scout.js");
}

export const match = (id, leagueId, home, away, hs, as, day, xg) => ({
  id, leagueId, date: day, timeUtc: "19:00", status: "finished",
  home: { id: home, name: home, imageUrl: null, score: hs },
  away: { id: away, name: away, imageUrl: null, score: as },
  coverage: { teamStatsReliable: true },
  stats: [{ key: "expected_goals", home: xg[0], away: xg[1] }, { key: "total_shots", home: 14, away: 9 }],
});

export const playedMatches = (league, cup, xg) => [
  match("m_aaaaa1", league, "t_aaaaa1", "t_aaaaa2", 2, 0, "2025-08-16", xg[0]),
  match("m_aaaaa2", league, "t_aaaaa2", "t_aaaaa3", 1, 1, "2025-08-23", xg[1]),
  match("m_aaaaa3", league, "t_aaaaa3", "t_aaaaa1", 0, 3, "2025-08-30", xg[2]),
  // A club's own read also carries its other competitions: they are not the league's.
  match("m_aaaaa4", cup, "t_aaaaa1", "t_outsid", 1, 0, "2025-09-17", xg[3]),
];

export function shotListFor({ homeShots, baseXg, baseX }) {
  return function shotList(id, home, away, [hs, as]) {
    const shot = (teamId, k, goal) => ({
      id: `${id}:${teamId}:${k}`,
      teamId,
      minute: 5 + k * 7,
      isGoal: goal,
      isOwnGoal: false,
      situation: k % 3 ? "regular_play" : "set_piece",
      xg: baseXg + (k % 4) / 20,
      x: baseX + (k % 10),
      y: 30 + (k % 20),
      isOnTarget: goal || k % 2 === 0,
    });
    return [
      ...Array.from({ length: homeShots }, (_, k) => shot(home, k, k < hs)),
      ...Array.from({ length: 6 }, (_, k) => shot(away, k, k < as)),
    ];
  };
}
