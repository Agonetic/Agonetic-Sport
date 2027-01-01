import test from "node:test";
import assert from "node:assert/strict";
import { React, renderToStaticMarkup } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";
import { openPage } from "./support/drive-component.mjs";
import { SUPPORTED_LANGUAGES, localeOf } from "../dashboard/frontend/src/i18n/config.js";
import { loadCoreMessages, translate } from "../dashboard/frontend/src/i18n/engine.js";
import { loadServerDetails } from "../dashboard/frontend/src/i18n/details-server.js";
import { translateDetail } from "../dashboard/frontend/src/i18n/details-client.js";

async function language(lang) {
  const core = await loadCoreMessages(lang);
  const details = await loadServerDetails(lang);
  return {
    lang, locale: localeOf(lang),
    t: (key, vars) => translate(core, key, vars, lang),
    td: (key, vars) => translateDetail(details, key, vars),
  };
}
const pt = await language("pt");
const hidden = () => null;
const h = React.createElement;
const load = tree({
  "i18n/I18nProvider.jsx": { useI18n: () => pt },
  "hooks/FootballContext.jsx": { useFootball: () => ({ href: String }), useFootballData: () => ({ season: "2026/2027" }) },
  "hooks/useAccess.js": { useAccess: () => "open" },
  "hooks/useMatchSection.js": hidden,
  "components/UI.jsx": { Segments: hidden },
  "components/PlanGate.jsx": hidden,
  "components/Hint.jsx": { Term: ({ children }) => children },
  "components/SelectPill.jsx": hidden,
  "services/season-read.js": { useSeasonRead: () => ({ value: {
    first: { minutes: 180, touches_box: 2 },
    second: { minutes: 180, touches_box: 4 },
  } }) },
});
const rows = ["2026-03-01", "2026-03-02"].map((date, i) => ({ matchId: "game" + i, date, minutes: 90 }));

test("the two halves use the same translated box touches label as the player metrics", () => {
  const Halves = load("components/PlayerHalves.jsx").default;
  const html = renderToStaticMarkup(h(Halves, { id: "p_123456" }));
  assert.ok(html.includes('>' + pt.t("metrics.touchesBox") + '</th><td>1,00</td><td>2,00</td>'), html);
});

test("the actions column in a player's match is localized", () => {
  const Reading = load("components/PlayerMatchReading.jsx").default;
  const html = renderToStaticMarkup(h(Reading, {
    row: rows[0], rows, profile: { rows }, group: "M", opponent: hidden, nameOf: String,
  }));
  assert.ok(html.includes("<th>" + pt.td("match.actionsLabel") + "</th>"), html);
});

test("an outfield player's score comparison uses the current language", async (t) => {
  const Context = load("components/PlayerContextCompare.jsx").default;
  const view = await openPage(t).mount(Context, { profile: { rows, role: { group: "M" } } });
  const choice = view.find(el => el.props.options?.some(option => option.value === "score"));
  assert.equal(choice.props.options.find(option => option.value === "score").label, pt.t("home.shotScore"));
});

test("the scouting checklist distinguishes won duels from the success percentage in every language", async (t) => {
  let context = pt;
  const { MetricPicker } = tree({
    "i18n/I18nProvider.jsx": { useI18n: () => context },
    "hooks/ResearchContext.jsx": {},
    "hooks/FootballContext.jsx": {},
    "hooks/useAccess.js": { useAccess: () => "open" },
    "components/UI.jsx": { Modal: ({ children }) => children },
    "components/PageFeedback.jsx": hidden,
    "components/PlanGate.jsx": {},
    "components/Icon.jsx": hidden,
  })("components/ResearchUI.jsx");
  const props = { value: ["duelsWon"], includeMeta: true };
  const view = await openPage(t).mount(MetricPicker, props);
  await view.fire(el => el.type === "button");
  const label = key => renderToStaticMarkup(view.find(el => el.type === "label" && el.key === key)).replace(/<[^>]+>/g, "");
  for (const lang of SUPPORTED_LANGUAGES) {
    context = await language(lang);
    await view.render(props);
    assert.equal(label("duelsWon"), context.t("metrics.duelsWon"), lang);
    for (const key of ["duelRate", "passAccuracy"])
      assert.equal(label(key), context.t("metrics." + key) + " (%)", lang);
    assert.equal(label("minutes"), context.t("research.avgMinutes"));
  }
});
