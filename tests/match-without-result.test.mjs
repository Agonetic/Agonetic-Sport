// A match whose day is two days past and that nobody gave a result to is not "to come" any more. On 28 December 2026 the end of
// the 2025/26 season in Azerbaijan, North Macedonia or Armenia was still in the lists of matches to come, eight months later.
import test, { mock } from "node:test";
import assert from "node:assert/strict";
import { React, compile, renderToStaticMarkup, src, defaultI18nStub } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";

const h = React.createElement;
const NOW = "2026-12-28T10:00:00Z";
const club = (id) => ({ id, name: id });
const match = (id, date, status = "not_started", more = {}) => ({
  id, date, status, season: "2025-2026", time_utc: null, home_team: club("a"), away_team: club("b"), league: { id: "l_v0000265" }, ...more,
});
// Both sides of the two days, in the source's own form: a date without a time, or with it.
const PAST = match("past", "2026-04-25"), OLD = match("old", "2026-12-25", "not_started", { time_utc: "2026-12-25T19:00:00Z" });
const LATE = match("late", "2026-12-26"), TODAY = match("today", "2026-12-28"), NEXT = match("next", "2027-01-15");
const ALL = [PAST, OLD, LATE, TODAY, NEXT];
test.beforeEach(() => mock.timers.enable({ apis: ["Date"], now: new Date(NOW) }));
test.afterEach(() => mock.timers.reset());

test("the matches to come of a competition, of a club and of a season's table leave out those nobody gave a result to", async () => {
  const [{ orderCompetitionMatches }, { clubFigures }, { outlookRows }] = await Promise.all(
    ["competition-matches", "followed", "league-outlook"].map((file) => src(`services/${file}.js`)),
  );
  const coming = ["late", "today", "next"];
  assert.deepEqual(orderCompetitionMatches(ALL, { status: "not_started" }).map((m) => m.id), coming);
  assert.deepEqual(clubFigures("a", { matches: ALL }).next.map((m) => m.id), coming);
  const played = match("played", "2026-04-01", "finished", { score_home: 1, score_away: 0 });
  assert.deepEqual(outlookRows([played, ...ALL], [], "all", 0).find((row) => row.id === "a").upcoming.map((m) => m.id), coming);
  // A result, a postponed match and an undated one are what they were.
  const others = [match("undated", ""), match("postponed", "2026-04-25", "postponed")];
  assert.deepEqual(orderCompetitionMatches(others, { status: "not_started" }).map((m) => m.id), ["undated"]);
  assert.deepEqual(orderCompetitionMatches(others, { status: "postponed" }).map((m) => m.id), ["postponed"]);
});

const stubs = {
  "next/link": { __esModule: true, default: ({ children }) => h("a", null, children) },
  "i18n/I18nProvider.jsx": defaultI18nStub,
  "hooks/FootballContext.jsx": { useFootballData: () => ({ season: "2026/2027", href: (path) => path, client: {} }) },
  "components/MatchForecastBar.jsx": { __esModule: true, default: () => h("b", null, "forecast") },
};

test("its row says so instead of « À venir », without a forecast", () => {
  const { MatchLink } = tree(stubs)("components/MatchLink.jsx");
  const row = (m) => renderToStaticMarkup(h(MatchLink, { match: { ...m, home: club("a"), away: club("b"), forecast: { home: 0.5, draw: 0.3, away: 0.2 } } }));
  const score = (m) => row(m).match(/class="score">(.*?)</)[1];
  assert.deepEqual([PAST, OLD, LATE, NEXT].map(score), ["Sans résultat", "Sans résultat", "À venir", "À venir"]);
  assert.deepEqual([PAST, NEXT].map((m) => row(m).includes("forecast")), [false, true]);
});

test("a nation's page keeps its places for the matches really to come", () => {
  const page = tree({
    ...stubs,
    "hooks/ResearchContext.jsx": { useResearch: () => ({}) },
    "hooks/useTabParam.js": { useTabParam: () => ["overview", () => {}] },
    "components/TeamHero.jsx": { __esModule: true, default: () => null },
    "components/TopBarDetailActions.jsx": { __esModule: true, default: () => null },
    "services/nations.js": {
      ...tree(stubs)("services/nations.js"),
      useNation: () => ({
        value: { id: "FRA", name: "France", season: "2026/2027", record: { played: 0 }, elo: [], tournaments: [], matches: ALL.map((m) => ({ ...m, season: "2026/2027", home: { id: "FRA", name: "France" }, away: { id: m.id, name: `Rival ${m.id}` } })) },
      }),
    },
  })("components/NationPages.jsx");
  const html = renderToStaticMarkup(h(page.NationProfile, { id: "FRA" }));
  assert.deepEqual(["past", "old", "late", "next"].map((id) => html.includes(`Rival ${id}`)), [false, false, true, true]);
});

test("a round's line counts the matches really to come, and says nothing of a round that has none", async () => {
  const { localizeMatchdaySummary } = await src("i18n/details-client.js");
  const td = (key, { count }) => `${key} ${count}`;
  const line = (...matches) => localizeMatchdaySummary({ matches }, td);
  assert.equal(line(PAST), "25 avr.");
  assert.equal(line(OLD, LATE, TODAY), "25 déc. – 28 déc. · match.matchesUpcoming_other 2");
});

test("the competition calendar applies two Paris days even at midnight, the spring change and with archived flags", async () => {
  const { orderCompetitionMatches } = await src("services/competition-matches.js");
  const next = (rows, now) => orderCompetitionMatches(rows, { status: "not_started", now: Date.parse(now) }).map((row) => row.id);
  const local = match("midnight", "2026-12-25", "not_started", { time_utc: "2026-12-25T23:30:00Z" });
  const archived = { ...PAST, status: null, finished: false };
  assert.deepEqual(next([local, archived, TODAY], NOW), ["midnight", "today"]);
});

test("the two days are Paris calendar days on both sides of daylight savings changes", async () => {
  const { orderCompetitionMatches } = await src("services/competition-matches.js");
  const next = (rows, now) => orderCompetitionMatches(rows, { status: "not_started", now: Date.parse(now) }).map((row) => row.id);
  // Monday 00:30 Paris, only 47.5 hours after Saturday midnight.
  assert.deepEqual(next([match("fri", "2027-03-26"), match("sat", "2027-03-27")], "2027-03-28T22:30:00Z"), ["sat"]);
  assert.deepEqual(next([match("sat", "2027-10-30"), match("sun", "2027-10-31")], "2027-11-01T22:30:00Z"), ["sat", "sun"]);
});

test("a round counts only open fixtures, never a cancelled, deferred or active game", async () => {
  const { localizeMatchdaySummary } = await src("i18n/details-client.js");
  const matches = ["canceled", "postponed", "in_play", "suspended"].map((status) => ({ ...TODAY, status }));
  const line = localizeMatchdaySummary({ matches: [...matches, NEXT, OLD] }, (_, { count }) => count + " next");
  assert.match(line, /1 next$/);
});

test("a club row takes an old missing result back to the results list", () => {
  const { MatchRowLink } = tree({
    ...stubs,
    "hooks/FootballContext.jsx": { useFootballData: () => ({ href: (_, params) => params.tab }) },
    "next/link": { __esModule: true, default: ({ children, href }) => h("a", { href }, children) },
  })("components/ClubScoutUI.jsx");
  const tab = (match) => renderToStaticMarkup(h(MatchRowLink, { match })).match(/href="([^"]+)"/)[1];
  assert.deepEqual([PAST, NEXT].map(tab), ["results", "upcoming"]);
});

test("an undated kickoff does not make last season's missing result eligible for odds", async () => {
  const { isUpcomingForOdds } = await src("services/forecasts.js");
  assert.deepEqual([PAST, NEXT].map((row) => isUpcomingForOdds(row)), [false, true]);
});
