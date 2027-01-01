import test from "node:test";
import assert from "node:assert/strict";
import { openPage } from "./support/drive-component.mjs";
import { tree } from "./support/render-tree.mjs";
import { defaultI18nContext, React, renderToStaticMarkup } from "./support/render-component.mjs";
import { domesticPlayoffBrackets } from "../dashboard/frontend/src/services/knockout-bracket.js";
import { normalizeOpenCup } from "../dashboard/frontend/src/services/cup-matches.js";
import en from "../dashboard/frontend/src/i18n/messages-core/en.js";
import { translate } from "../dashboard/frontend/src/i18n/engine.js";

const Bracket = tree({
  "next/link": ({ children, href }) => React.createElement("a", { href }, children),
  "components/UI.jsx": { Media: ({ url }) => React.createElement("img", { src: url }), Empty: () => null },
  "i18n/I18nProvider.jsx": { useI18n: () => ({
    ...defaultI18nContext, lang: "en", locale: "en-GB",
    t: (key, vars) => translate(en, key, vars, "en"),
    td: (key, vars) => ({
      "comp.round.secondRound": "Second round",
      "comp.round.secondRoundShort": "2nd round",
    })[key] ?? defaultI18nContext.td(key, vars),
  }) },
})("components/KnockoutBracket.jsx").default;
const draw = props => renderToStaticMarkup(React.createElement(Bracket, props));
const byClass = name => el => el.props.className === name;
const won = (roundName, home, away) => ({ key: home + roundName, home, away, roundName, score: [1, 0], status: "finished" });
const final = won("Final", "Seattle", "Austin");

test("a series names all its games in displayed team order, independently of first and second legs", () => {
  const team = name => ({ name, id: name });
  const game = (index, home, away, score_home, score_away) => ({
    id: "m" + index, date: "2027-10-0" + index, round_name: "Final", status: "finished", score_home, score_away,
    home_team: team(home), away_team: team(away),
  });
  const games = [game(1, "Seattle", "Austin", 2, 0), game(2, "Austin", "Seattle", 1, 0), game(3, "Seattle", "Austin", 2, 1)];
  const show = games => draw({ matches: domesticPlayoffBrackets(games)[0].matches, hrefForMatch: id => "/match/" + id });
  const series = show(games);
  assert.match(series, /<a href="\/match\/m1">G1 2–0<\/a><a href="\/match\/m2">G2 0–1<\/a><a href="\/match\/m3">G3 2–1<\/a>/);
  assert.doesNotMatch(series, /aller et retour/);
  assert.match(series, /role="group" aria-label="[^"]*série[^"]*"/);
  const tie = show(games.slice(0, 2));
  assert.match(tie, /role="group" aria-label="[^"]*aller et retour[^"]*"/);
  assert.match(tie, /Aller 2–0<\/a><a href="\/match\/m2">Retour 0–1/);
});

test("both halves translate the opening group round and retain the full second round label", () => {
  const group = (group, teams, date) => teams.flatMap((team1, i) => teams.slice(i + 1).map(team2 =>
    ({ round: "Matchday 1", group, team1, team2, date, score: { ft: [1, 0] } })));
  const show = (season, preceding) => draw({
    competition: "world-cup-history", season, nationalTeams: true,
    matches: normalizeOpenCup([
      ...preceding,
      ...group("Group A", ["Spain", "Italy", "Portugal"], season + "-07-08"),
      ...group("Group B", ["England", "Belgium", "France"], season + "-07-09"),
      { round: "Final", team1: "Spain", team2: "England", score: { ft: [3, 0] }, date: season + "-07-15" },
    ]),
  });
  const opening = show("1930", []);
  assert.match(opening, /class="knockout-labels"/);
  assert.match(opening, />Groups<\/button>/);
  assert.equal(opening.match(/<span>Groups<\/span>/g)?.length, 2);
  assert.doesNotMatch(opening, />Groupes</);
  const second = show("1974", group("Group 1", ["Spain", "Poland", "France"], "1974-06-13"));
  assert.equal(second.match(/<span>Second round<\/span>/g)?.length, 2);
  assert.match(second, />2nd round<\/button>/);
});

test("the phone picker names its group and keeps the selected round pressed", async t => {
  const { mount } = openPage(t);
  const view = await mount(Bracket, { matches: [won("Semi-finals", "Seattle", "Miami"), won("Semi-finals", "Austin", "Dallas"), final] });
  const picker = view.find(byClass("segmented-control knockout-rounds"));
  assert.equal(picker.props["aria-label"], defaultI18nContext.td("cup.bracketRoundAria"));
  assert.equal(picker.props.role, "group");
  const button = el => el.type === "button";
  const values = () => view.all(button).map(el => el.props["aria-pressed"]);
  assert.deepEqual(values(), [false, true]);
  await view.fire(button);
  assert.deepEqual(values(), [true, false]);
});

for (const [label, early] of [
  ["qualifier", [won("Semi-finals", "Seattle", "Miami")]],
  ["round of 64", [won("Round of 64", "Seattle", "Miami"), won("Round of 64", "Austin", "Dallas")]],
]) test("the grid follows the " + label + " opening and closing without a window resize", async t => {
  const { mount, window } = openPage(t);
  const view = await mount(Bracket, { matches: [...early, final] });
  let top = 100;
  const props = {};
  window.scrollY = 35;
  view.find(byClass("knockout-grid")).props.ref.current = {
    getBoundingClientRect: () => ({ top }),
    style: { setProperty: (name, value) => (props[name] = value) },
  };
  const details = view.find(el => el.type === "details");
  for (const [open, y] of [[true, 210.6], [false, 100]]) {
    top = y;
    details.props.onToggle?.({ currentTarget: { open } });
    assert.equal(props["--knockout-top"], Math.round(y + 35) + "px");
  }
  top = 120;
  window.emit("resize");
  assert.equal(props["--knockout-top"], "155px");
});
