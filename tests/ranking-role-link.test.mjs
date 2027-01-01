import test from "node:test";
import assert from "node:assert/strict";
import { openPage } from "./support/drive-component.mjs";
import { tree } from "./support/render-tree.mjs";
import { defaultI18nStub, React } from "./support/render-component.mjs";

const load = tree({
  "i18n/I18nProvider.jsx": defaultI18nStub,
  "i18n/details-client.js": {},
  "next/navigation": { useSearchParams: () => window.location.searchParams },
  "next/link": () => null,
  "hooks/useStaticRender.js": { useStaticQuery: params => params },
  "hooks/FootballContext.jsx": { useFootballData: () => ({ season: "2026/2027" }) },
  "hooks/useEntryState.js": {},
  "services/ballon-dor.js": {},
  "services/nations.js": {},
  "services/resources.js": {},
  "services/resource-bootstrap.js": {},
  "services/bootstrap-manifest.js": {},
  "services/club-resources.js": {},
  "services/preference-effects.js": {},
  ...Object.fromEntries(["Layout", "UI", "RatingBoard", "HomeCommon", "Icon", "SelectPill", "SeasonSelect",
    "SettingsPicker", "RankingSkeleton", "PowerPlayerAnalysis", "PowerRankingUI", "Hint"].map(name =>
    ["components/" + name + ".jsx", () => null])),
});
const { default: Ranking } = load("views/PowerRankingPage.jsx");

for (const tab of ["", "&tab=players"]) {
  test("clearing a role keeps the player ranking " + (tab ? "with an explicit tab" : "on a role-only link"), async t => {
    const page = openPage(t);
    window.location = new URL("https://site.example/power-ranking/?role=goalkeeper&season=2026" + tab);
    window.history.replaceState = (_, __, to) => { window.location = new URL(to, window.location); };
    const screen = await page.mount(Ranking);
    const table = () => screen.find(e => e.props.players);
    assert.equal(table().props.role, "goalkeeper");
    const options = table().props.roleFilter.props.children(() => {}).props.children;
    await React.act(() => options[0].props.onClick());
    await screen.render({});
    assert.equal(window.location.searchParams.has("role"), false);
    assert.equal(window.location.searchParams.get("season"), "2026");
    assert.equal(window.location.searchParams.get("tab"), "players");
    assert.equal(table().props.role, "");
  });
}

test("the two rankings share position names and retain unknown source labels", () => {
  const { ROLE_LABEL, ROLE_BY_LABEL, positionLabelFor } = load("services/power-ranking.js");
  for (const [id, label] of Object.entries(ROLE_LABEL)) {
    assert.equal(ROLE_BY_LABEL[label], id);
    assert.equal(positionLabelFor({ position: label }, key => key), label);
    assert.equal(positionLabelFor({ position: label }, key => "en/" + key), "en/ranking.position." + id);
  }
  assert.equal(positionLabelFor({ position: "Utility" }, () => "unused"), "Utility");
  assert.equal(positionLabelFor({}, () => "unused"), "");
});
