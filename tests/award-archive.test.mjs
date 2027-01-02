import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { React, renderToStaticMarkup } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";
import { awardRows } from "../dashboard/frontend/src/services/award-rows.js";
import * as award from "../dashboard/frontend/src/services/ballon-dor.js";
import * as power from "../dashboard/frontend/src/services/power-ranking.js";
import en from "../dashboard/frontend/src/i18n/messages-core/en.js";

const archive = JSON.parse(
  readFileSync(
    new URL(
      "../dashboard/frontend/src/services/award-2026-12-14.json",
      import.meta.url,
    ),
    "utf8",
  ),
);
const day = archive.method.computedAt.slice(0, 10);
const now = new Date(
  Date.parse(archive.method.computedAt) + 86400000,
).toISOString();
const show = ({ children }) => children;
const page = ({
  version,
  computedAt = now,
  past = false,
  season = archive.season,
  settled = false,
  view = "ranking",
}) => {
  const rows = awardRows({
    rows: [
      {
        playerId: archive.rows[0].playerId,
        rank: 1,
        name: "Latest",
        score: 55,
      },
    ],
    method: { version, computedAt },
  });
  const params = new URLSearchParams({
    awardView: view,
    awardDate: past ? day : "",
  });
  const Page = tree({
    "next/link": show,
    "next/navigation": { useSearchParams: () => params },
    "hooks/useStaticRender.js": { useStaticQuery: (v) => v },
    "hooks/FootballContext.jsx": {
      useFootballData: () => ({ season, href: () => null }),
    },
    "hooks/useFavourites.js": () => ({ players: new Set() }),
    "hooks/useAwardComparison.js": {},
    "components/UI.jsx": {
      AsyncState: ({ resource, children }) => children(resource.value),
      Media: () => null,
      Segments: ({ value }) => value,
    },
    "components/HoverCard.jsx": { useHoverBubble: () => ({}) },
    "components/RatingBoard.jsx": {
      fmt: String,
      Delta: ({ value }) => String(value),
      useBoardLabels: () => ({}),
    },
    "components/Layout.jsx": ({ subnav, children }) =>
      React.createElement(React.Fragment, null, subnav, children),
    "components/Hint.jsx": {
      Term: ({ hint, children }) =>
        React.createElement(React.Fragment, null, hint, children),
    },
    "components/AwardPerformance.jsx": show,
    "components/Icon.jsx": show,
    "components/SeasonSelect.jsx": show,
    "components/RankingSkeleton.jsx": show,
    "services/power-ranking.js": power,
    "services/ballon-dor.js": {
      ...award,
      useAwardResource: () => ({ value: rows }),
      isAwardSeasonSettled: () => settled,
      useBreakoutResource: () => ({
        value: [{ ...rows[0], percentile: 0, minutes: 270, regulars: 30 }],
      }),
    },
    "i18n/I18nProvider.jsx": {
      useI18n: () => ({
        t: (key) => en[key] || key,
        lang: "en",
        locale: "en-US",
      }),
    },
  })("views/PlayerRankingPage.jsx").default;
  return renderToStaticMarkup(React.createElement(Page, { archive }));
};

test("the breakout cutoff admits a player tied with all 30 peers", () => {
  const html = page({ view: "breakouts" });
  assert.match(html, /80th percentile/);
  assert.match(html, /Ties do not count/);
  assert.doesNotMatch(html, /Regulars|starters/);
  assert.match(html, />0 %/);
  assert.doesNotMatch(html, /award-dates/);
});

test("the December selection survives a scoring change without comparing incompatible points", () => {
  const current = page({ version: "vega-award-v3.1" });
  assert.match(current, /award-dates">latest/);
  assert.match(current, /Latest/);
  assert.match(current, /different scoring methods/);
  assert.doesNotMatch(current, /data-change="true"|Δ/);
  const saved = page({ version: "vega-award-v3.1", past: true });
  assert.match(saved, /award-dates">past/);
  assert.ok(saved.includes(archive.rows[0].name));
  assert.match(saved, /different scoring methods/);
  assert.doesNotMatch(saved, /Latest|Δ/);
});

test("same-method updates show changes only for the current table and a later date in the same open season", () => {
  const version = archive.method.version;
  const latest = page({ version });
  assert.match(latest, /data-change="true"/);
  assert.doesNotMatch(latest, /different scoring methods/);
  assert.match(page({ version, past: true }), /data-change="false"/);
  for (const options of [
    { season: "2031/2032" },
    { settled: true },
    { computedAt: archive.method.computedAt },
    { computedAt: "invalid" },
    { version: undefined },
  ])
    assert.doesNotMatch(
      page({ version, ...options }),
      /award-dates|different scoring methods|Δ/,
    );
});
