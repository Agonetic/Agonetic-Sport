import test from "node:test";
import assert from "node:assert/strict";
import { playersBody } from "../backend/api/src/match-families.mjs";
import { localizePeriodLabel } from "../dashboard/frontend/src/i18n/details-client.js";
import { defaultI18nStub, React, renderToStaticMarkup } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";

const h = React.createElement;
const stats = values => playersBody([{ player_public_id: "p_aaaaa1", ...values }])[0];
const keeper = stats({ position_id: 11, high_claims: 1, xgot_faced: 0.3 });
const load = tree({
  "i18n/I18nProvider.jsx": defaultI18nStub,
  "components/UI.jsx": { AsyncState: ({ children }) => children(), Segments: () => null },
  "components/PlanGate.jsx": () => null,
  "hooks/useAccess.js": { useAccess: () => "open" },
  "hooks/useMatchPlayerStats.js": () => ({ data: [] }),
  "hooks/useMatchSection.js": () => ({ data: { players: [{
    player: keeper.player, periods: [{ period: "FirstHalf", stats: stats({ minutes_played: 45 }).stats }],
  }] } }),
});
const { default: Metrics, periodLabel, periodShort } = load("components/PlayerMetrics.jsx");
const { default: PlayerData } = load("components/PlayerData.jsx");
const missing = /class="missing-value"/;

test("keeper-only statistics exclude missing outfield rows even without saves or goals conceded", () => {
  const show = row => renderToStaticMarkup(h(Metrics, { row, showMissing: true }));
  const html = show(keeper);
  assert.match(html, /data-metric-key="keeper_high_claim"/);
  assert.match(html, /data-metric-key="expected_goals_on_target_faced"/);
  assert.doesNotMatch(html, missing);
  for (const column of ["diving_saves", "high_claims", "punches", "saves_inside_box", "sweeper_actions",
    "penalties_saved", "goals_prevented", "xgot_faced", "saves", "goals_conceded", "throw_ins"])
    assert.doesNotMatch(show(stats({ position_id: 11, [column]: 0 })), missing, column);
  const outfield = show(stats({ position_id: 61, minutes_played: 20, saves: 0, goals_conceded: 1, xgot_faced: 0 }));
  assert.equal((outfield.match(/class="missing-value"/g) || []).length, 4);
});

test("a known keeper with only minutes in a half does not get outfield placeholders", () => {
  const show = positionId => renderToStaticMarkup(h(PlayerData, { row: { playerId: "p_aaaaa1", positionId } }));
  assert.match(show(11), /data-metric-key="minutes_played"/);
  assert.doesNotMatch(show(11), missing);
  assert.match(show(0), missing);
});

test("period labels distinguish short and long forms and keep unknown periods verbatim", () => {
  for (const period of ["All", "FirstHalf", "SecondHalf", "ExtraFirstHalf", "ExtraSecondHalf"]) {
    assert.equal(periodLabel(period, String), "metrics.period." + period);
    assert.equal(periodShort(period, String), "metrics.periodShort." + period);
    assert.equal(localizePeriodLabel(period, String, String), periodShort(period, String));
  }
  for (const label of [periodLabel, periodShort, localizePeriodLabel])
    assert.equal(label("Another", () => assert.fail("unknown period")), "Another");
});
