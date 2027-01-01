// The images a phone does not show on opening (docs/audits/2026-12-27/FAILURE_MODES_PHONE_IMAGES.md): the crests of the
// home's strip past its edge, the bottom of its cards, those of a player's last matches. The page's HTML asked for them
// before its code, and the page answered a tap later. On a phone they wait for the code; a computer, which shows them,
// asks for them as before.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import path from "node:path";
import {
  React,
  compile,
  defaultI18nContext,
  renderToStaticMarkup,
  root,
} from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";

const { Media } = tree({ "components/PhoneFold.jsx": {} })("components/UI.jsx");
const url = `https://cdn.pitchapi.dev/images/team/${"0f".repeat(32)}.webp`;
const image = (props) =>
  React.createElement(Media, { name: "A", kind: "club", url, ...props });
const classOf = (html) => /^<span class="([^"]*)"/.exec(html)[1].split(" ");

test("PI-1 the image stays in the HTML, lazy, under a class that takes its box away on a phone", async () => {
  const html = renderToStaticMarkup(image({ afterCode: "phone" }));
  assert.ok(classOf(html).includes("later"));
  assert.match(
    html,
    /<img [^>]*loading="lazy"[^>]*src="https:\/\/[^"]+\.webp"/,
  );
  // Nothing else of the image changes: a computer draws the one of before.
  assert.equal(html.replace(" later", ""), renderToStaticMarkup(image()));
  assert.ok(
    !classOf(renderToStaticMarkup(image({ afterCode: false }))).includes(
      "later",
    ),
  );
  const css = await fs.readFile(
    path.join(root, "dashboard/frontend/src/components/UI.module.css"),
    "utf8",
  );
  assert.match(
    css,
    /@media \(max-width: 480px\) and \(scripting: enabled\) \{\s*\.later\.later img \{\s*display: none;/,
  );
});

test("PI-2 once the page's code runs, nothing holds it", () => {
  const running = { useHydrated: () => true, useStaticRender: () => null };
  const { Media: Drawn } = tree({
    "components/PhoneFold.jsx": {},
    "hooks/useStaticRender.js": running,
  })("components/UI.jsx");
  const html = renderToStaticMarkup(
    React.createElement(Drawn, {
      name: "A",
      kind: "club",
      url,
      afterCode: "phone",
    }),
  );
  assert.ok(!classOf(html).includes("later"));
  assert.match(html, /<img /);
});

test("PI-3 the strip: a phone shows the match before the anchor, the anchor and the next one, whatever comes around", async () => {
  const asked = [];
  const Link = ({ prefetch, ...props }) => React.createElement("a", props);
  const team = (name) => ({ id: "t_" + name, name, image_url: null });
  const one = (id) => ({
    id,
    tick: "live",
    time: 0,
    fixture: {
      id,
      status: "in_play",
      home_team: team(id),
      away_team: team(id),
      league: { id: "l", name: "League" },
    },
  });
  const strip = {
    days: [
      {
        day: "2026-12-26",
        matches: Array.from({ length: 14 }, (_, i) => one("m" + i)),
      },
    ],
    ahead: true,
  };
  const { HomeTicker } = await compile("components/HomeMatchday.jsx", {
    "next/link": { __esModule: true, default: Link },
    "./Icon.jsx": { __esModule: true, default: () => null },
    "./PhoneFold.jsx": {},
    "./NationalFlag.jsx": {},
    "./Hint.jsx": {},
    "./UI.jsx": {
      Media: ({ name, defer, afterCode }) => (
        asked.push([name, defer, afterCode]),
        null
      ),
    },
    "./LiveFirst.jsx": await compile("components/LiveFirst.jsx", {
      "../services/live-first.js": { liveFirstScript: () => "" },
    }),
    "../hooks/FootballContext.jsx": {
      useFootballData: () => ({ href: () => "/", manifest: {} }),
    },
    "../hooks/useCrestColours.js": {},
    "../hooks/useLiveMatch.js": { __esModule: true, default: () => null },
    "../services/national-flags.js": {},
    "../services/match-live.js": {
      liveTickState: () => ({ tone: "live", clock: "En direct", scores: null }),
    },
    "../services/forecasts.js": { liveForecast: () => null },
    "../services/resources.js": {},
    "../services/format.js": {},
    "../services/grades.js": {},
    "../services/match-shots.js": {},
    "../services/home-insights.js": {
      scoreboardTicker: () => strip,
      leagueOf: () => "l",
      shortCompetition: () => "L",
      weekPeriodLabel: () => "",
      tickForecast: () => null,
    },
    "./HomeCommon.jsx": {
      shortDay: () => "sam.",
      clubLabel: String,
      matchHref: () => "/m",
      fixtureHref: () => "/f",
    },
    "../i18n/I18nProvider.jsx": { useI18n: () => defaultI18nContext },
  });
  const atOnce = (anchor) => {
    asked.length = 0;
    strip.anchor = anchor;
    renderToStaticMarkup(
      React.createElement(HomeTicker, {
        results: [],
        competitions: new Map(),
        now: 0,
      }),
    );
    assert.equal(asked.length, 28);
    const names = (keep) =>
      [...new Set(asked.filter(keep).map(([name]) => name))].join(" ");
    return {
      phone: names(([, defer, after]) => !defer && after !== "phone"),
      computer: names(([, defer]) => !defer),
    };
  };
  assert.deepEqual(atOnce("m5"), {
    phone: "m4 m5 m6",
    computer: "m3 m4 m5 m6 m7 m8 m9 m10 m11 m12",
  });
  assert.equal(atOnce("m0").phone, "m0 m1 m2");
  // Results only: the strip opens at its left.
  assert.equal(atOnce(null).phone, "m0 m1 m2");
});
