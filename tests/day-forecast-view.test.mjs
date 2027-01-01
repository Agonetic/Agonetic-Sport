import test from "node:test";
import assert from "node:assert/strict";
import {
  defaultI18nContext,
  defaultI18nStub,
  React,
  renderToStaticMarkup,
} from "./support/render-component.mjs";
import { mount, tree } from "./support/render-tree.mjs";
import { analysisStyles } from "../dashboard/frontend/src/components/analysis-styles.js";
import {
  CLEAR_GAP,
  matchVerdict,
} from "../dashboard/frontend/src/services/day-review.js";
import { fmt } from "../dashboard/frontend/src/services/format.js";

const { t, td } = defaultI18nContext;
const prediction = { home: 0.3293, draw: 0.369, away: 0.3017 };
function entry(id, status, extra = {}) {
  return {
    kickoff: null,
    fixture: {
      id: "m_" + id,
      league: { id: "l_" + id, name: "League " + id },
      status,
      home_team: { id: "a", name: "Lens" },
      away_team: { id: "b", name: "Lille" },
      score_home: 1,
      score_away: 0,
      forecast: status === "finished" ? null : prediction,
      ...extra,
    },
  };
}

// Draw the actual league selection and loader before opening the analysis.
async function analysis(entries) {
  const view = { names: [], controls: {} };
  const nothing = () => null;
  const children = ({ children }) => children;
  const Page = tree({
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "hooks/FootballContext.jsx": {
      useFootball: () => ({ statusKnown: true, href: () => "/" }),
    },
    "hooks/useAccess.js": { useDepth: () => ({ open: false }) },
    "hooks/useBoxWidth.js": () => [null, 640, 150],
    "services/forecasts.js": {
      winProbabilityResource: () => [
        "before",
        () => ({ points: [{ minute: 0, ...prediction }] }),
      ],
      useMatchWinProbability: nothing,
    },
    "services/match-nav.js": {
      loadMatchNav: () => ({
        matches: entries.map(({ fixture }) => ({
          id: fixture.id,
          home: { xg: fixture.xg?.[0] },
          away: { xg: fixture.xg?.[1] },
        })),
      }),
    },
    "services/resources.js": {
      useResource(key, load) {
        view.load = load;
        return { value: view.value };
      },
      primeHeldResource: async (key, load, options) => load(options),
    },
    "next/link": children,
    "components/SeasonTip.jsx": ({ children }) =>
      React.Children.toArray(children).filter(
        (child) => child.type !== "style",
      ),
    "components/HomeCommon.jsx": { clubLabel: String },
    "components/UI.jsx": {
      Empty: children,
      Skeleton: nothing,
      Segments({ label, items, onChange }) {
        view.controls[label] = { items, onChange };
        return null;
      },
      Media({ className, name }) {
        if (className === "crest an-league") view.names.push(name);
        return null;
      },
    },
  })("components/DayAnalysis.jsx").default;
  view.page = React.createElement(Page, { entries });
  renderToStaticMarkup(view.page);
  view.value = await view.load({ signal: new AbortController().signal });
  view.html = renderToStaticMarkup(view.page);
  view.games = view.html.split('id="day-games"').at(-1);
  return view;
}

test("the favourite column shows a team's chance even when a draw is likelier", async () => {
  const view = await analysis([
    entry("a", "not_started"),
    entry("b", "not_started", {
      forecast: { ...prediction, home: prediction.away, away: prediction.home },
    }),
  ]);
  assert.ok(view.games.includes(td("analysis.day.short")));
  const shares = [...view.games.matchAll(/class="an-share"(.+?)<\/b>/g)].map(
    (m) => m[1],
  );
  assert.equal(shares.length, 2);
  assert.match(shares[0], /Lens.*33 %/);
  assert.match(shares[1], /Lille.*33 %/);
});

test("in-play and suspended matches keep their pre-match forecasts with a status", async () => {
  const view = await analysis([
    entry("a", "in_play"),
    entry("b", "suspended", { score_away: 1 }),
    entry("c", "finished"),
  ]);
  const labels = view.controls[td("analysis.day.which")].items.map(
    ([, label]) => label,
  );
  assert.ok(
    !labels.some((label) => label.includes(td("analysis.day.coming"))),
    labels.join(", "),
  );
  assert.ok(view.games.includes(t("common.live")));
  assert.ok(view.games.includes(t("calendar.suspended")));
  assert.ok(view.html.includes(t("report.kickoffForecast")));
  assert.ok(view.html.includes("1–0"));
  assert.ok(view.games.includes("1–1"));
});

test("a future selection does not hide that other matches already started", async () => {
  const view = await analysis([
    entry("a", "not_started"),
    entry("b", "suspended", { score_away: null }),
  ]);
  assert.ok(view.games.includes(t("report.kickoffForecast")));
  assert.ok(view.games.includes(t("calendar.suspended")));
  assert.ok(!view.games.includes("1–0"));
});

test("a capped day with its only forecast outside the cut is distinct from a fully read empty day", async () => {
  const day = Array.from({ length: 15 }, (_, i) =>
    entry(String(i).padStart(2, "0"), "not_started", {
      forecast: i === 14 ? prediction : null,
    }),
  );
  const partial = await analysis(day);
  assert.equal(partial.value.length, 14);
  assert.ok(
    partial.html.includes(td("analysis.day.coverage", { count: 0, total: 15 })),
    partial.html,
  );
  assert.ok(!partial.html.includes(td("analysis.day.none")));
  assert.equal(
    (await analysis(day.slice(0, 14))).html,
    td("analysis.day.none"),
  );
  assert.ok((await analysis(day.slice(-1))).games.includes("Lens"));
});

test("the minimum gap includes decimal differences exactly at the boundary", () => {
  for (const [home, away, contradicts] of [
    [0.9, 1.2, true],
    [1.2, 0.9, true],
    [1.2, 0.9001, false],
  ]) {
    assert.equal(
      matchVerdict({
        home: { score: 1, xg: home },
        away: { score: 1, xg: away },
      }).contradicts,
      contradicts,
    );
  }
});

test("the contradiction count explains its minimum expected-goal gap", async () => {
  const view = await analysis([
    entry("a", "finished", { xg: [1.1, 1.2] }),
    entry("b", "finished", { xg: [1.1, 1.5] }),
  ]);
  assert.ok(view.html.includes("1/2"));
  assert.ok(
    view.html.includes(
      td("analysis.day.findContradict") + " (|ΔxG| ≥ " + fmt(CLEAR_GAP) + ")",
    ),
  );
});

test("control puts a measured tie ahead of an unknown gap", async (testContext) => {
  const view = await analysis([
    entry("a", "finished"),
    entry("b", "finished", { xg: [1, 1] }),
    entry("c", "finished", { xg: [1.5, 1] }),
    entry("d", "finished", { xg: [1, 2.5] }),
  ]);
  const page = await mount(testContext);
  await page.render(view.page);
  view.names.length = 0;
  await page.act(() =>
    view.controls[td("analysis.day.sort")].onChange("control"),
  );
  assert.deepEqual(view.names, [
    "League d",
    "League c",
    "League b",
    "League a",
  ]);
});

test("game rows use their four phone columns when teams move into column one at 760px", () => {
  const phone = analysisStyles.split("@media(max-width:760px)").at(-1);
  assert.match(phone, /\.an-game>\.an-id\{grid-column:1/);
  assert.match(phone, /\.an-game\{[^}]*grid-template-columns:var\(--phone\)/);
  assert.match(
    analysisStyles,
    /@media\(max-width:640px\)\{\.an-row\{grid-template-columns:var\(--phone,var\(--cols\)\)/,
  );
});
