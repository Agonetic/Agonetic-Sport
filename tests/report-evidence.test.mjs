import test from "node:test";
import assert from "node:assert/strict";
import { tree } from "./support/render-tree.mjs";
import { renderToStaticMarkup } from "./support/render-component.mjs";
import {
  buildClubReport,
  buildMatchReport,
  buildPlayerReport,
} from "../dashboard/frontend/src/server/report-data.js";
import {
  cardCopy,
  cardDate,
} from "../dashboard/frontend/src/i18n/cards-server.js";
import { SUPPORTED_LANGUAGES } from "../dashboard/frontend/src/i18n/config.js";

import {
  reportImages,
  reportMatchTitle,
} from "../dashboard/frontend/src/services/reports.js";
import * as brand from "../dashboard/frontend/src/brand-mark.js";
const load = tree({ "brand-mark.js": brand });
const { card } = load("server/report-cards.jsx");
const { ogCard } = load("server/og-cards.jsx");
const today = new Date("2027-01-02T12:00Z");
const season = "2026/2027";
const home_team = { id: "t1", name: "North" };
const away_team = { id: "t2", name: "South" };
const match = (fields = {}, more = {}) =>
  buildMatchReport(
    {
      id: "m1",
      match: {
        data: { home_team, away_team, status: "not_started", ...fields },
      },
      ...more,
    },
    today,
  );
const club = (more = {}) =>
  buildClubReport(
    {
      id: "t1",
      season,
      read: { data: { teams: [home_team] } },
      ...more,
    },
    today,
  );
const player = (more = {}) =>
  buildPlayerReport(
    {
      id: "p1",
      season,
      profile: { data: { name: "Alex" } },
      ...more,
    },
    today,
  );
const asText = (node) =>
  renderToStaticMarkup(node)
    .replace(/<[^>]+>/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .replaceAll("&gt;", ">")
    .replaceAll("&lt;", "<");
const text = (report, n, lang = "en") => asText(card(report, n, {}, lang));

test("a single reported score does not decide the match or unlock result cards", () => {
  for (const fields of [{ score_home: 1 }, { score_away: 2 }]) {
    const report = match({ status: "finished", ...fields });
    assert.equal(reportMatchTitle(report.match), "North – South");
    assert.deepEqual(reportImages(report), [1]);
    assert.deepEqual(
      [report.match.home.score, report.match.away.score],
      [null, null],
    );
  }
  const draw = match({ status: "finished", score_home: 0, score_away: 0 });
  assert.equal(reportMatchTitle(draw.match), "North 0–0 South");
  assert.deepEqual(reportImages(draw), [1, 2, 3, 4, 5, 6]);
});

test("the day on both images follows the Paris kickoff across the winter and summer boundaries", () => {
  for (const [time, day] of [
    ["2027-07-14T22:30Z", "2027-07-15"],
    ["2027-07-14T21:30Z", "2027-07-14"],
    ["2027-12-27T23:45Z", "2027-12-28"],
    ["2027-12-27T00:00Z", "2027-12-27"],
  ]) {
    const date = time.slice(0, 10);
    const r = match({ date, time_utc: time });
    const og = ogCard(
      "match",
      { seo: { date, time, homeName: "North", awayName: "South" } },
      {},
      "en",
    );
    for (const rendered of [text(r, 1), asText(og)])
      assert.ok(rendered.includes(cardDate(day, "en")), rendered);
  }
  assert.ok(
    text(match({ date: "2027-12-27" }), 1).includes(
      cardDate("2027-12-27", "en"),
    ),
  );
});

test("only numbered rounds are given a matchday prefix", () => {
  assert.match(text(match({ round_name: "12" }), 1), /Matchday 12/);
  assert.doesNotMatch(
    text(match({ round_name: "Quarter-finals" }), 1),
    /Matchday/,
  );
  assert.match(
    text(match({ round_name: "Quarter-finals" }), 1),
    /Quarter-finals/,
  );
});

test("a breakout flag alone does not give the player two zeroth places", () => {
  const r = player({ power: { player: { breakout: true } } });
  for (const lang of SUPPORTED_LANGUAGES)
    assert.ok(text(r, 1, lang).includes(cardCopy(lang).unrankedYet), lang);
  assert.match(
    text(player({ power: { player: { rank: 4, roleRank: 2, score: 61 } } }), 1),
    /4th/,
  );
});

test("a flat valuation of zero gives finite coordinates on both chart paths", () => {
  const history = ["2026-03-01", "2026-10-19"].map((date) => ({
    date,
    valueEur: 0,
  }));
  const image = renderToStaticMarkup(
    card(player({ values: { data: { history } } }), 5),
  );
  assert.ok((image.match(/<path /g) || []).length >= 2);
  assert.doesNotMatch(image, /NaN|Infinity/);
});

test("unavailable and separate ranking pools cannot establish a cutoff", () => {
  for (const clubs of [
    null,
    { rows: [{ teamId: "t9", score: 97, rank: 1 }] },
  ]) {
    const shown = text(club({ clubs }), 1);
    assert.doesNotMatch(shown, /outside top 200/i);
  }
  assert.match(
    text(
      club({
        clubs: {
          rows: [{ teamId: "t1", rank: 9, score: 78, elo: 1800, eloChange: 1 }],
        },
      }),
      1,
    ),
    /9th/,
  );
});

test("a projected total cannot break a tie in the current standings", () => {
  const row = (id, points, projectedPoints) => ({
    id,
    name: id,
    played: 1,
    points,
    projectedPoints,
    place: 1,
  });
  const result = (points, total) =>
    club({
      projection: { teams: [row("t1", 3, 74), row("t2", points, total)] },
    }).outlook;
  for (const total of [70, 76]) {
    assert.equal(result(3, total).position, null);
    assert.deepEqual(
      result(3, total).table.map((t) => t.id),
      ["t1", "t2"],
    );
    assert.equal(result(3, total).projectedPoints, 74);
  }
  assert.equal(result(1, 76).position, 1);
});

const shares = { home: 0.45, draw: 0.27, away: 0.28 };
const withTeams = { home: 0.52, draw: 0.25, away: 0.23 };
test("prefer live points, then two confirmed teams, then the original forecast", () => {
  const forecast = {
    forecast: shares,
    lineups: { home: {}, away: {}, forecast: withTeams },
  };
  assert.equal(match({}, { forecast }).before.home, 52);
  assert.equal(
    match(
      {},
      {
        forecast,
        live: { points: [{ minute: 0, home: 0.6, draw: 0.2, away: 0.2 }] },
      },
    ).before.home,
    60,
  );
  forecast.lineups.away = null;
  assert.equal(match({}, { forecast }).before.home, 45);
});

test("live stoppage-time goals follow the extended clock and finished reports keep the fixed axis", () => {
  function marker(status, last, minute, added, extraTime = false) {
    const points = [
      { ...shares, minute: 0 },
      { ...withTeams, minute: last },
    ];
    const events = [{ kind: "goal", side: "home", minute, added }];
    const r = match(
      { status },
      { live: { status, extraTime, events, points } },
    );
    const html = renderToStaticMarkup(card(r, 3));
    assert.deepEqual([r.events[0].minute, r.events[0].added], [minute, added]);
    return /d="M ([\d.]+) 0 L [\d.]+ 640"/.exec(html)?.[1];
  }
  assert.equal(marker("in_play", 92, 90, 2), "936.0");
  assert.equal(marker("in_play", 92, 92, 2), "936.0");
  assert.equal(marker("finished", 90, 90, 2), "936.0");
  assert.equal(marker("finished", 120, 90, 2, true), "702.0");
});

test("round labels together but retain the raw report fields and numeric bar widths", () => {
  const forecast = { home: 0.8495, draw: 0.1054, away: 0.0452 };
  const fixture = {
    id: "m1",
    status: "not_started",
    date: "2027-03-02",
    home_team,
    away_team,
    forecast,
  };
  const r = club({
    read: { data: { teams: [home_team], fixtures: [fixture] } },
  });
  const [next] = r.upcoming;
  assert.deepEqual([next.win, next.draw, next.loss], [85, 11, 5]);
  assert.match(text(r, 6), /85 %.*11 %.*4 %/);
  const close = match(
    {},
    { forecast: { forecast: { home: 0.996, draw: 0.003, away: 0.001 } } },
  );
  assert.deepEqual(close.before, { home: 100, draw: 0, away: 0 });
  assert.match(text(close, 5), /> 99 %.*< 1 %.*< 1 %/);
  assert.doesNotMatch(renderToStaticMarkup(card(close, 5)), /NaN|Infinity/);
});

test("the pre-match label for 0.6 percent rounds to one on the page and the card", () => {
  const forecast = { home: 0.946, draw: 0.048, away: 0.006 };
  const r = match({}, { forecast: { forecast } });
  assert.match(text(r, 5), /94 %.*5 %.*South 1 %/);
});

test("kickoffs without a known offset cannot supply a Paris time", () => {
  const shown = text(
    match({ date: "2027-07-14", time_utc: "2027-07-14T23:30:00" }),
    1,
  );
  assert.ok(shown.includes(cardDate("2027-07-14", "en")), shown);
  assert.doesNotMatch(shown, /\(Paris\)/);
});

test("a single appearance without expected goals has a singular match count", () => {
  const preview = (matches) =>
    asText(ogCard("player", { seo: { name: "Alex", matches } }, {}, "en"));
  assert.match(preview(1), /1 match\b/);
  assert.match(preview(2), /2 matches/);
});
test("a single shot in a player's best match uses the singular", () => {
  const appearance = {
    playerId: "p1",
    teamId: "t1",
    matchId: "m1",
    minutes: 90,
    gradeZ: 1,
    grade: 78,
    shots: 1,
  };
  const played = {
    id: "m1",
    date: "2026-09-10",
    status: "finished",
    home: { ...home_team, score: 1 },
    away: { ...away_team, score: 0 },
  };
  const r = player({
    read: { data: { matches: [played], appearances: [appearance] } },
  });
  assert.match(text(r, 6), /1 shot\b/);
});
