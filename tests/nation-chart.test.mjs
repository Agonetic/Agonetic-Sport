import assert from "node:assert/strict";
import test from "node:test";
import { React, renderToStaticMarkup } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";

const days = [1, 2, 3, 4, 5].map(i => "2021-09-0" + i);
const history = scores => scores.map((elo, i) => ({ date: days[i], elo }));
const nations = [
  ["home", [1760, 1755, 1757, 1752, 1752]],
  ["return", [1750, 1734, 1732, 1751]],
  ["drop", [1740, 1734]],
  ["rise", [1700, 1735]],
  ["hidden", [1700, 1705]],
].map(([id, scores]) => ({ id, name: id, history: history(scores), players: [] }));

const { default: NationAnalysis } = tree({
  "next/link": ({ children }) => children,
  "hooks/useNationRivals.js": () => ({ nations, all: [] }),
  "hooks/useForecastModel.js": () => ({ loading: false }),
  "hooks/FootballContext.jsx": { useFootballData: () => ({}) },
  "hooks/useBoxWidth.js": () => [null, 800],
  "i18n/I18nProvider.jsx": { useI18n: () => ({ t: String, td: String, locale: "en" }) },
  "i18n/details-client.js": { formatDayMonthIso: String, localizeNationCompetition: String },
  "components/SelectPill.jsx": () => null,
  "components/UI.jsx": { Missing: () => null },
  "components/SeasonTip.jsx": ({ children }) => children,
})("components/NationAnalysis.jsx");

function render(count) {
  const nation = { id: "home", name: "Home", elo: nations[0].history };
  const matches = days.slice(1, count + 1).map((date, i) => ({
    date, home: nation, away: { id: "other", name: "Other" }, homeScore: i, awayScore: 1, competition: "Friendly",
  }));
  return renderToStaticMarkup(React.createElement(NationAnalysis, { nation, nameOf: String, matches }));
}

test("the Elo plot breaks at a drop below the axis and resumes on the day of recovery", () => {
  const html = render(0);
  const path = id => html.match(new RegExp('data-nation="' + id + '" d="([^"]*)"'))?.[1];
  // Five evenly spaced dates from x=38 to x=708, with the lower limit 1735 at y=456.
  assert.match(path("home"), /^M38.0 .*H708$/);
  assert.equal(path("return"), "M38.0 288.0H205.5V456.0M540.5 456.0V276.8H708");
  assert.equal(path("drop"), "M38.0 400.0H205.5V456.0");
  assert.equal(path("rise"), "M205.5 456.0H708");
  assert.equal(path("hidden"), undefined);
  assert.doesNotMatch(html, />drop<|>hidden</);
});

test("the Elo gain and loss buttons only appear with the chart they open", () => {
  for (const count of [1, 2, 3]) {
    const html = render(count);
    assert.equal(html.includes('id="nation-moves"'), count > 2);
    assert.equal(html.includes("analysis.nation.findWorst"), count > 2);
    assert.equal(html.includes("analysis.nation.findBest"), count > 2);
  }
});
