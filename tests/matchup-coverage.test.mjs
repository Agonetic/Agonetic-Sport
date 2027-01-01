import test from "node:test";
import assert from "node:assert/strict";
import { openPage } from "./support/drive-component.mjs";
import { React } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";
import { computeMatchupModel } from "../dashboard/frontend/src/services/match-preview-insights.js";

test("the tactical footnote follows the selected metric and defending club", async (t) => {
  const Segments = () => null;
  const load = tree({
    "i18n/I18nProvider.jsx": { useI18n: () => ({ td: (key, vars) => vars?.count ?? key }) },
    "services/format.js": { number: String },
    "services/match-preview-insights.js": { computeMatchupModel },
    "components/UI.jsx": { Segments, Card: ({ children }) => children, ClubCrest: () => null },
  });
  const Card = load("components/MatchupTactique.jsx").default;
  const attack = { channels: { left: { share: 35 }, centre: { share: 35 }, right: { share: 30 } } };
  const defence = (xt) => ({ gi: {}, xg: {}, xt: {}, samples: { gi: 14, xg: 10, xt } });
  const matchup = {
    sampleMatches: 14,
    availableMetrics: ["gi", "xg", "xt"],
    attacking: { home: attack, away: attack },
    defensive: { home: defence(8), away: defence(6) },
  };
  const screen = await openPage(t).mount(Card, { match: {}, matchup });
  assert.doesNotMatch(screen.html(), /matchupFlaw/);
  const positive = { ...matchup, defensive: { ...matchup.defensive, away: { ...matchup.defensive.away, gi: { CF: 0.3 } } } };
  await screen.render({ match: {}, matchup: positive });
  assert.match(screen.html(), /matchupFlawReal/);
  assert.deepEqual(computeMatchupModel(positive).top3.map(({slot}) => slot), ["CF"]);
  await screen.render({ match: {}, matchup });
  const count = () => screen.find((el) => el.props?.className === "footnote").props.children;
  const select = (value) => React.act(() => {
    const buttons = screen.find((el) => el.props?.action).props.action.props.children;
    buttons.find((el) => el.props.items.some(([key]) => key === value)).props.onChange(value);
  });
  assert.equal(count(), 14);
  await select("xt");
  assert.equal(count(), 6);
  await select("away");
  assert.equal(count(), 8);
  await select("xg");
  assert.equal(count(), 10);
  // A cached preview from before per-metric coverage still has the common count.
  const legacy = { ...matchup, defensive: { ...matchup.defensive, home: { ...matchup.defensive.home, samples: undefined } } };
  await screen.render({ match: {}, matchup: legacy });
  assert.equal(count(), 14);
});
