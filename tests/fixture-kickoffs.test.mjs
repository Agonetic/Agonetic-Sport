import test from "node:test";
import assert from "node:assert/strict";
import {
  defaultI18nContext,
  defaultI18nStub,
  React,
  renderToStaticMarkup,
} from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";
import * as formatters from "../dashboard/frontend/src/i18n/formatters.js";
import { localizeMatchdaySummary } from "../dashboard/frontend/src/i18n/details-client.js";
import {
  competitionHighlights,
  highlightKickoff,
} from "../dashboard/frontend/src/services/competition-highlights.js";
import { upcomingFixtures } from "../dashboard/frontend/src/services/fixtures.js";
import { defaultMatchday } from "../dashboard/frontend/src/services/competition-matchdays.js";
import {
  navRounds,
  unsetTime,
  withoutUnsetTimes,
} from "../dashboard/frontend/src/services/match-nav.js";

const h = React.createElement;
const fixture = (id, date, time_utc = null) => ({
  id,
  date,
  time_utc,
  status: "not_started",
  home_team: { id: "h", name: "Lens" },
  away_team: { id: "a", name: "Lille" },
});

for (const named of [true, false])
  test(
    "the upcoming link opens today's untimed " + (named ? "round" : "week"),
    () => {
      const matches = [
        fixture("today", "2026-10-15"),
        fixture("later", "2026-10-22"),
      ];
      const rounds = named
        ? { today: { name: "1" }, later: { name: "2" } }
        : {};
      const groups = navRounds({ matches, rounds });
      assert.equal(groups.length, 2);
      for (const [time, id] of [
        ["10:00", "today"],
        ["23:00", "later"],
      ]) {
        const now = Date.parse("2026-10-15T" + time + ":00Z");
        const key = defaultMatchday(groups, "not_started", now);
        assert.equal(competitionHighlights(matches, now).upcoming[0].id, id);
        assert.equal(groups.find((g) => g.key === key).matches[0].id, id);
      }
    },
  );

test("a timestamp without an offset supplies only its known calendar day", () => {
  const raw = fixture("raw", null, "2027-07-07T22:30:00");
  const now = Date.parse("2027-07-06T09:00:00Z");
  const week = { start: "2027-07-05", end: "2027-07-11" };
  assert.deepEqual(upcomingFixtures([raw], { now, week }), [
    { fixture: raw, kickoff: null, day: "2027-07-07" },
  ]);
  assert.deepEqual(competitionHighlights([raw], now).upcoming, [raw]);
  assert.match(
    localizeMatchdaySummary(
      { matches: [raw] },
      defaultI18nContext.td,
      "en-GB",
      "Pacific/Auckland",
    ),
    /^7 Jul/,
  );
});

test("an impossible calendar date cannot roll a kickoff into March", () => {
  assert.equal(
    highlightKickoff(fixture("bad", null, "2027-02-29T23:00:00Z")),
    null,
  );
  assert.equal(
    highlightKickoff({ timeUtc: "2028-02-29T23:00:00Z" }),
    Date.UTC(2028, 1, 29, 23),
  );
});

test("one zero-padded round number keeps every club in the next inferred round", () => {
  const games = ["AB", "CD", "EF", "AC", "BE", "DF"].map((id, i) => ({
    ...fixture(id, i < 3 ? "2026-12-01" : "2026-12-08"),
    status: i < 3 ? "finished" : "not_started",
    home_team: { id: id[0] },
    away_team: { id: id[1] },
  }));
  const rounds = {
    AB: { name: "01" },
    CD: { name: "1" },
    EF: { name: "League Stage - Round 1" },
  };
  const groups = navRounds({ matches: games, rounds });
  assert.deepEqual(
    groups.map((g) => [g.key, g.matches.map((m) => m.id)]),
    [
      ["regular:1", ["AB", "CD", "EF"]],
      ["regular:2", ["AC", "BE", "DF"]],
    ],
  );
  assert.ok(groups.every((g) => g.label.startsWith("Phase de ligue")));
});

test("a season of different raw kickoffs cannot mask one real midnight", () => {
  const match = fixture("m_0", "2027-07-07", "2027-07-07T00:00:00Z");
  const season = [
    match,
    ...Array.from({ length: 4 }, (_, i) =>
      fixture(i, match.date, match.date + "T12:00:00Z"),
    ),
  ];
  assert.equal(unsetTime(match, season), false);
  assert.equal(
    unsetTime(
      match,
      season.map((m) => ({ ...m, timeUtc: match.time_utc })),
    ),
    true,
  );
});

test("a round spanning a local midnight puts its earliest displayed day first", () => {
  const date = "2027-03-16";
  const matches = Array.from({ length: 5 }, (_, i) =>
    fixture("m_" + i, date, date + "T00:00:00Z"),
  );
  matches.push(fixture("late", date, date + "T01:00:00Z"));
  const group = { matches: withoutUnsetTimes(matches) };
  const summary = (zone) =>
    localizeMatchdaySummary(group, defaultI18nContext.td, "en-GB", zone);
  assert.match(summary("America/Los_Angeles"), /^15 Mar – 16 Mar/);
  assert.match(summary("Europe/Paris"), /^16 Mar ·/);
});

const football = () => ({ href: (page) => page });
const childrenOnly = ({ children }) => children;
const components = (timeZone, extra = {}) =>
  tree({
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "i18n/formatters.js": { ...formatters, useVisitorTimeZone: () => timeZone },
    "next/link": { __esModule: true, default: childrenOnly },
    "hooks/FootballContext.jsx": {
      useFootballData: football,
      useFootball: football,
    },
    "components/UI.jsx": { Card: childrenOnly, Media: () => null },
    ...extra,
  });

test("the highlights keep date-only days and distinguish a real midnight from five placeholders", (t) => {
  t.mock.timers.enable({
    apis: ["Date"],
    now: Date.parse("2027-07-06T09:00:00Z"),
  });
  const Highlights = components("Pacific/Auckland")(
    "components/CompetitionHighlights.jsx",
  ).default;
  const draw = (matches) => {
    const html = renderToStaticMarkup(
      h(Highlights, { competition: { id: "l_1" }, matches }),
    );
    return [...html.matchAll(/<time [^>]+>(.*?)<\/time>/g)].map(
      ([, text]) => text,
    );
  };
  const date = "2027-07-07";
  const midnight = Array.from({ length: 5 }, (_, i) =>
    fixture("m_" + i, date, date + "T00:00:00Z"),
  );
  assert.deepEqual(draw(midnight.slice(0, 1)), ["7 juil. 2027 · 12:00"]);
  assert.deepEqual(draw([fixture("other", date)]), ["7 juil. 2027"]);
  assert.deepEqual(draw([fixture("raw", null, date + "T22:30:00")]), [
    "7 juil. 2027",
  ]);
  assert.deepEqual(draw(midnight), Array(4).fill("7 juil. 2027"));
});

test("a followed player's next game uses the visitor's day while the previous game keeps its date", () => {
  const YourPlayers = components("America/New_York")(
    "components/HomeYourPlayers.jsx",
  ).default;
  const next = {
    time: Date.parse("2026-12-27T00:30:00Z"),
    home: { name: "Lens" },
    away: { name: "Lille" },
  };
  const player = {
    playerId: "p_1",
    name: "A",
    team: "Lille",
    matches: [{ matchId: "m_a", date: "2026-12-25" }],
    next,
  };
  const html = renderToStaticMarkup(
    h(YourPlayers, {
      players: [player],
      now: Date.parse("2026-12-26T20:00:00Z"),
    }),
  );
  assert.match(html, /25 déc\./);
  assert.ok(
    html
      .toLowerCase()
      .includes(defaultI18nContext.t("common.today").toLowerCase()),
  );
});

let access, fixtures;
const { PlayerGames } = components("Asia/Tokyo", {
  "hooks/useAccess.js": { useAccess: () => access },
  "components/PlayerScoutRail.jsx": { usePlayerFixtures: () => fixtures },
  "components/PlayerMatchReading.jsx": {
    __esModule: true,
    default: () => null,
  },
  "components/Hint.jsx": { Term: childrenOnly },
  "components/PhoneFold.jsx": { useCardFold: () => ({ wrap: childrenOnly }) },
})("components/PlayerScoutOverview.jsx");
function games(group, permission, next = []) {
  access = permission;
  fixtures = next;
  const row = {
    playerId: "p_a",
    matchId: "m1",
    date: "2026-12-25",
    minutes: 90,
    passesAccurate: 37,
    touches: 41,
  };
  const profile = { id: row.playerId, role: { group }, rows: [row] };
  return renderToStaticMarkup(h(PlayerGames, { profile, matches: [] }));
}

test("a player's next match day follows the local clock unless kickoff is unknown", (t) => {
  t.mock.timers.enable({
    apis: ["Date"],
    now: Date.parse("2027-01-01T10:00:00Z"),
  });
  const html = games("D", "open", [
    fixture("a", "2027-01-03", "2027-01-03T22:00:00Z"),
    fixture("b", "2027-01-05"),
  ]);
  assert.match(html, /<time>04\/01<\/time>.*07:00.*<time>05\/01<\/time>/);
});

test("completed passes appear once in the defender and midfielder match logs with either level of detail", () => {
  for (const group of ["D", "M", "G"]) {
    for (const access of ["open", "locked", "pending"]) {
      const log = games(group, access).split("ps-match-log")[1];
      assert.equal(log.match(/>37<\/td>/g)?.length, 1, group + " " + access);
      const titles = [...log.matchAll(/<th[^>]*>([^<]+)<\/th>/g)].map(
        ([, title]) => title,
      );
      assert.equal(new Set(titles).size, titles.length);
      assert.equal(titles.length, log.match(/<td[ >]/g).length);
    }
  }
});
