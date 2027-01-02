import { React, compile, defaultI18nContext, renderToStaticMarkup, src } from "./render-component.mjs";

const insights = await src("services/home-insights.js");
const Child = ({ children }) => children ?? null;

export async function featuredMatch({
  Media = () => null, useResource = () => ({}), goals = [], shotMinute = String, useI18n = () => defaultI18nContext,
}) {
  const { MatchOfTheWeek } = await compile("components/HomeMatchday.jsx", {
    "next/link": { __esModule: true, default: ({ prefetch, ...props }) => React.createElement("a", props) },
    "./Icon.jsx": { __esModule: true, default: () => null },
    "./PhoneFold.jsx": { PhoneFoldToggle: () => null },
    "./LiveFirst.jsx": {},
    "./UI.jsx": { Media, Segments: () => null },
    "./NationalFlag.jsx": {},
    "../services/national-flags.js": {},
    "./Hint.jsx": { Term: Child },
    "../hooks/FootballContext.jsx": { useFootballData: () => ({ href: (path) => path }) },
    "../hooks/useCrestColours.js": { __esModule: true, default: () => ({}) },
    "../hooks/useLiveMatch.js": {},
    "../services/resources.js": { useResource },
    "../services/grades.js": {},
    "../services/format.js": { number: String },
    "../services/match-live.js": {},
    "../services/forecasts.js": {},
    "../services/match-shots.js": {},
    "../services/home-insights.js": { ...insights, homeShotReview: () => ({ rows: [], timeline: { events: [], total: {}, goals } }) },
    "./HomeCommon.jsx": { shotMinute, clubLabel: String, Kicker: Child, lastName: String, matchHref: () => "/match", ordinal: String, shortDay: String },
    "../i18n/I18nProvider.jsx": { useI18n },
  });
  return (fields = {}, ranks = new Map()) => {
    const match = { id: "m", date: "2026-12-05", league: "L", home: { id: "a", name: "A", score: 1 }, away: { id: "b", name: "B", score: 0 }, ...fields };
    return renderToStaticMarkup(React.createElement(MatchOfTheWeek, { match, ranks }));
  };
}
