import { React } from "./render-component.mjs";

// A match waiting for its live feed. Each view supplies the components it exercises.
export function matchDetailStubs(stubs, match, now) {
  return {
    ...stubs,
    "next/link": { __esModule: true, default: ({ prefetch, ...props }) => React.createElement("a", props) },
    "next/navigation": { useSearchParams: () => new URLSearchParams("id=" + match.id) },
    "../hooks/FootballContext.jsx": { useFootball: () => ({ href: () => "/", data: { appearances: [] }, allCompetitions: [], manifest: {}, client: {}, season: match.season }) },
    "../hooks/useLiveMatch.js": { useLiveMatchState: (id, open) => ({ data: null, settling: open }) },
    "../hooks/useStaticRender.js": { useStaticQuery: (query) => query, useStaticTime: () => now },
    "../services/forecasts.js": { useMatchWinProbability: () => null },
    "../services/match-preview.js": { ...stubs["../services/match-preview.js"], useCompetitionTable: () => ({}) },
    "../services/match-reserve.js": { ...stubs["../services/match-reserve.js"], useHoldWindow: () => false },
    "../services/match-grades.js": { ...stubs["../services/match-grades.js"], useMatchGrades: () => null },
    "../services/resources.js": { ...stubs["../services/resources.js"], useResource: () => ({ data: null }), useResourceState: () => ({ data: null }) },
  };
}
