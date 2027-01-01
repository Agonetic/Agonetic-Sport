import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { localeOf } from "../dashboard/frontend/src/i18n/config.js";
import {
  pluralKey,
  setActiveLocale,
  translate,
} from "../dashboard/frontend/src/i18n/engine.js";
import {
  localizeReturnSummary,
  translateDetail,
} from "../dashboard/frontend/src/i18n/details-client.js";
import { React, renderToStaticMarkup } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";

function messages(lang) {
  const load = (part) =>
    JSON.parse(
      readFileSync(
        new URL(
          `../dashboard/frontend/public/i18n/${part}/${lang}.json`,
          import.meta.url,
        ),
        "utf8",
      ),
    );
  const core = load("core"),
    details = load("details");
  return {
    lang,
    locale: localeOf(lang),
    t: (key, vars) => translate(core, key, vars, lang),
    td: (key, vars) => translateDetail(details, key, vars),
  };
}

test("Dutch results subtract expected results, expressed in the same units as wins and draws", () => {
  const hint = messages("nl").t("nations.colResultsMinusExpectedHint");
  assert.doesNotMatch(hint, /Elo-punten/i);
  assert.match(hint, /1.*½.*0/);
});

test("German returns describe the share of normal playing time in game order", () => {
  const { t, td, locale } = messages("de");
  const report = localizeReturnSummary(
    {
      absence: { days: 14, matchesMissed: 2 },
      matchesBack: 2,
      curve: [
        { match: 2, share: 0.91 },
        { match: 1, share: 0.8 },
      ],
    },
    td,
    t,
    locale,
  );
  assert.match(
    report.base,
    /üblichen Einsatzzeit.*80 % im 1\., 91 % im 2\. Rückkehrspiel\./,
  );
});

test("tracked games report the coverage denominator", () => {
  assert.match(
    messages("de").td("player.phys.trackedPartial", {
      tracked: 2,
      finished: 3,
    }),
    /2 von 3 Wettbewerbsspielen/,
  );
});

test("the completed round determines the singular noun, even in a long season", (ctx) => {
  setActiveLocale("de");
  ctx.after(() => setActiveLocale("fr"));
  const { td } = messages("de");
  const rounds = (done) =>
    td(pluralKey("match.roundsPlayed", done), { done, total: 38 });
  assert.equal(rounds(1), "1 Spieltag von 38 absolviert");
  assert.equal(rounds(2), "2 von 38 Spieltagen absolviert");
});

test("a missing rating and an unplayed game are different in a short player history", () => {
  const { td } = messages("en");
  for (const grades of ["6.5", "6.5 · —"]) {
    const hint = td("match.preview.last5GradesTip", { grades });
    assert.match(hint, /up to (five|5).*team matches.*—.*no rating/i);
    assert.ok(hint.endsWith(grades));
  }
});

test("a chart filtered to league games measures a gap between visible fixtures", () => {
  assert.match(
    messages("en").td("player.chart.daysWithoutPlaying", { days: 14 }),
    /14 d between/,
  );
  assert.match(
    messages("nl").td("player.chart.daysWithoutPlaying", { days: 14 }),
    /14 d tussen/,
  );
});

test("first goals and concessions use the match count of each group", () => {
  for (const [lang, words] of [
    ["de", ["Spiel", "Spiele", "Spiele", "Spiele"]],
    ["ru", ["матч", "матча", "матчей", "матчей"]],
  ]) {
    const i18n = messages(lang);
    const load = tree({ "i18n/I18nProvider.jsx": { useI18n: () => i18n } });
    load("i18n/engine.js").setActiveLocale(lang);
    const { GameState } = load("components/ClubScoutUI.jsx");
    for (const [i, matches] of [1, 2, 5, 12].entries()) {
      const bucket = { matches, w: 0, d: 0, l: matches, points: 0 };
      const states = {
        scoredFirst: bucket,
        concededFirst: { ...bucket, matches: 1 },
        matches: matches + 1,
        comebacks: [],
        collapses: [],
      };
      const body = renderToStaticMarkup(
        React.createElement(GameState, { states }),
      );
      assert.deepEqual(
        [...body.matchAll(/<dd>(\d+) <small>([^<]+)<\/small>/g)].map(
          ([, n, word]) => [n, word],
        ),
        [
          [String(matches), words[i]],
          ["1", words[0]],
        ],
      );
    }
  }
});

test("Russian shot trends show the size of each group and the earlier match sample", () => {
  const i18n = messages("ru");
  let trend = false;
  const load = tree({
    react: {
      ...React,
      useState: (value) =>
        React.useState(trend && value === "situations" ? "trend" : value),
    },
    "i18n/I18nProvider.jsx": { useI18n: () => i18n },
    "hooks/FootballContext.jsx": {
      useFootball: () => ({}),
      useFootballData: () => ({ href: () => "#" }),
    },
    "hooks/useAccess.js": { useAccess: () => "open" },
    "components/UI.jsx": { Segments: () => null },
    "components/Icon.jsx": { __esModule: true, default: () => null },
  });
  load("i18n/engine.js").setActiveLocale("ru");
  const rows = [1, 2, 3, 4].map((n) => ({
    matchId: "m" + n,
    minutes: 90,
    shots: 1,
    xg: 0.2,
    starter: true,
    positionId: 85,
    date: "2027-01-0" + n,
  }));
  const shots = rows.map(({ matchId }) => ({
    matchId,
    id: "s" + matchId,
    x: 94,
    y: 51,
    xg: 0.2,
    isGoal: true,
    situation: "regular_play",
    coordinateFrame: "acting_ltr",
  }));
  const render = (file, props) =>
    renderToStaticMarkup(
      React.createElement(load("components/" + file + ".jsx").default, props),
    );
  const short = render("SeasonShots", {
    shots: shots.slice(0, 1),
    rows: rows.slice(0, 1),
  });
  trend = true;
  const full = render("SeasonShots", { shots, rows });
  const prior = render("PlayerMatchReading", {
    row: rows.at(-1),
    rows,
    group: "F",
    profile: { rows },
    nameOf: String,
    opponent: () => null,
    onChoose: () => {},
  });
  assert.deepEqual(
    [
      short.match(/1\/1 (\p{L}+)/u)?.[1],
      full.match(/2 \p{L}+ · 180 min/gu),
      prior.match(/[^>]*270 min/)?.[0],
    ],
    [
      "матч",
      ["2 матча · 180 min", "2 матча · 180 min"],
      "Предыдущих матчей: 3 · 270 min",
    ],
  );
});
