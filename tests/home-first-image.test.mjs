// Only the two unique score crests should be requested eagerly. Their large
// decorative copies are themselves LCP candidates and use the same URLs.
import { presentHome } from "../backend/api/src/home-presentation.mjs";
import test from "node:test";
import assert from "node:assert/strict";
import { React, compile, defaultI18nContext, renderToStaticMarkup, src } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";

const insights = await src("services/home-insights.js");
const Child = ({ children }) => children ?? null;
const asked = [];
const standings = [];
const Media = ({ className, name, priority = false }) => (asked.push([className || "", name, priority]), null);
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
  "../services/resources.js": { useResource: (key, _, enabled) => {
    if (key.startsWith("home-competition-table:")) standings.push(enabled);
    return {};
  } },
  "../services/grades.js": {},
  "../services/format.js": { number: String },
  "../services/match-live.js": {},
  "../services/forecasts.js": {},
  "../services/match-shots.js": {},
  "../services/home-insights.js": { ...insights, homeShotReview: () => ({ rows: [], timeline: { events: [], total: {}, goals: [] } }) },
  "./HomeCommon.jsx": { shotMinute: String, clubLabel: String, Kicker: Child, lastName: String, matchHref: () => "/match", ordinal: String, shortDay: String },
  "../i18n/I18nProvider.jsx": { useI18n: () => defaultI18nContext },
});

test("the two crests of the match of the week are asked for at once, and nothing else of its card", () => {
  const match = { id: "m", date: "2026-12-05", league: "L", home: { id: "a", name: "A", score: 1 }, away: { id: "b", name: "B", score: 0 } };
  renderToStaticMarkup(React.createElement(MatchOfTheWeek, { match, ranks: new Map() }));
  assert.deepEqual(asked.filter(([, , first]) => first), [["", "A", true], ["", "B", true], ["crest home-crest-lg", "A", "low"], ["crest home-crest-lg", "B", "low"]]);
  assert.ok(asked.length > 2, "the card draws other images");
});

test("in the page's HTML they do not wait to be seen, nor pass in front of the styles", () => {
  const url = `https://cdn.pitchapi.dev/images/team/${"0f".repeat(32)}.webp`;
  const { Media: Image } = tree({ "components/PhoneFold.jsx": {} })("components/UI.jsx");
  const html = (priority) => renderToStaticMarkup(React.createElement(Image, { name: "A", url, priority }));
  const [low, first] = [html("low"), html(true)];
  assert.match(low, /<img [^>]*loading="eager" fetchPriority="low"/);
  assert.doesNotMatch(low, /rel="preload"/);
  // The portrait of the player of the week, and the crests of a match's page, stay asked for first.
  assert.match(first, /<link rel="preload" as="image"[^>]*fetchPriority="high"/);
  assert.match(first, /<img [^>]*loading="eager" fetchPriority="high"/);
});

test("the featured match reuses compact ranks only in its own league", () => {
  const match = { id: "m", date: "2027-12-05", season: "2027/2028", league: "L", leagueId: "l_A",
    home: { id: "a", name: "A", score: 1 }, away: { id: "b", name: "B", score: 0 } };
  const ranks = new Map(presentHome({ ranks: [["a", { leagueId: "l_A", rank: 1 }], ["b", { leagueId: "l_B", rank: 2 }]] }).ranks);
  standings.length = 0;
  const html = renderToStaticMarkup(React.createElement(MatchOfTheWeek, { match, ranks }));
  assert.deepEqual(standings, [false, true]);
  assert.match(html, /<small>1 · L/);
  assert.doesNotMatch(html, /<small>2 · L/);
});
