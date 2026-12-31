import test from "node:test";
import assert from "node:assert/strict";
import { cupEditionTable, cupTable } from "../dashboard/frontend/src/services/catalog-client.js";
import { normalizeSupplementalCup, numberedCupRounds } from "../dashboard/frontend/src/services/cup-matches.js";
import { bracketWinner, combineCupLegs } from "../dashboard/frontend/src/services/knockout-bracket.js";
import { readFileSync } from "node:fs";
import { tree } from "./support/render-tree.mjs";
import { React, renderToStaticMarkup, defaultI18nContext } from "./support/render-component.mjs";
import { SUPPORTED_LANGUAGES, localeOf } from "../dashboard/frontend/src/i18n/config.js";
import { translateDetail } from "../dashboard/frontend/src/i18n/details-client.js";
import { normalizeOpenCup } from "../dashboard/frontend/src/services/cup-matches.js";

test("the cup clients keep play and kicks separate when the return comes first in the feed", async (t) => {
  const first = { date: "2030-04-04", gw: "5", home: "Blue", away: "Red", ft_home: "2", ft_away: "0" };
  const last = { date: "2030-04-11", gw: "6", home: "Red", away: "Blue", ft_home: "3", ft_away: "1", penalties: [5, 3] };
  const results = [last, first, { ...first, home: "Gold", away: "Green" }, { ...last, home: "Green", away: "Gold", penalties: [2, 4] }];
  const fixtures = [{ date: "2030-05-01", gw: "7", home: "Red", away: "Gold", penalties: [2, 3] }];
  t.mock.method(globalThis, "fetch", async (url) => {
    const u = new URL(url, "https://api.test");
    if (u.pathname === "/api/cups/edition") return Response.json({ results, fixtures });
    assert.equal(u.pathname, "/api/cup-table");
    return Response.json(u.searchParams.get("kind") === "results" ? results : fixtures);
  });
  const season = "2029/2030";
  const edition = await cupEditionTable("l_v0000001", season);
  const table = (kind) => cupTable("AUT_CUP_ofb-cup", season, kind);
  for (const read of [edition, { results: await table("results"), fixtures: await table("fixtures") }]) {
    const matches = normalizeSupplementalCup(read.results, read.fixtures);
    const ties = combineCupLegs(numberedCupRounds(matches, "2030-04-12"));
    const semi = ties.find((m) => m.home === "Blue");
    assert.deepEqual([semi.score, semi.penalties, bracketWinner(semi)], [[3, 3], [3, 5], "red"]);
    assert.equal(bracketWinner(ties.find((m) => m.home === "Gold")), "gold");
    const final = ties.find((m) => m.roundName === "Final");
    assert.equal(bracketWinner(final), null);
    assert.ok(!final.penalties);
    assert.deepEqual(matches.find((m) => m.home === "Red" && m.status === "finished").notes, ["tirs au but 5 – 3"]);
  }
});

test("a missing or unusable shoot-out cannot choose a winner", () => {
  const row = { home: "Blue", away: "Red", date: "2030-05-01", ft_home: "0", ft_away: "0", gw: "5" };
  for (const extra of [{}, { status: "awarded", penalties: [2, 1] }, ...[null, [3], [4, null], [2, 2], [-1, 2], [3, 5, 4]].map((penalties) => ({ penalties }))]) {
    const [match] = numberedCupRounds(normalizeSupplementalCup([{ ...row, ...extra }], []));
    assert.deepEqual(match.score, [0, 0]);
    assert.ok(!match.penalties && !match.notes?.length);
    assert.equal(bracketWinner(match), null);
  }
});

test("the cup list shows extra time only when confirmed and translates the score of the kicks", () => {
  let language;
  const { CupMatchList } = tree({
    "next/link": { __esModule: true, default: ({ children }) => children },
    "i18n/I18nProvider.jsx": { useI18n: () => language },
    "hooks/FootballContext.jsx": { useFootballData: () => ({ href: (path) => path }), useFootballFilters: () => ({}) },
  })("components/CupCompetition.jsx");
  const row = { home: "A", away: "B", date: "2031-02-24", ft_home: "2", ft_away: "2", penalties: [10, 9] };
  const games = [
    normalizeOpenCup([{ team1: "A", team2: "B", date: row.date, score: { ft: [0, 0], et: [2, 2], p: [10, 9] } }]),
    normalizeSupplementalCup([{ ...row, regulation: [0, 0], extra_time: [2, 2] }], []),
  ];
  for (const lang of [...SUPPORTED_LANGUAGES].reverse()) {
    const details = JSON.parse(readFileSync(new URL("../dashboard/frontend/public/i18n/details/" + lang + ".json", import.meta.url), "utf8"));
    const td = (key, vars) => translateDetail(details, key, vars);
    language = { ...defaultI18nContext, lang, locale: localeOf(lang), td };
    for (const matches of games) {
      const html = renderToStaticMarkup(React.createElement(CupMatchList, { matches, status: "finished", page: 1 }));
      assert.ok(html.includes(td("cup.noteExtraTime") + " · " + td("cup.noteShootout") + " 10 – 9"), lang + " " + html);
    }
  }
});

test("canceled, awarded and contradictory reports cannot put a fake phase in the match list", () => {
  const row = { home: "A", away: "B", date: "2031-01-21", ft_home: "2", ft_away: "2" };
  for (const extra of [{ extra_time: [1, 2] }, { extra_time: [2, null] },
    { extra_time: [2, 2], status: "awarded" }, { extra_time: [2, 2], regulation: [3, 1] }]) {
    assert.ok(!normalizeSupplementalCup([{ ...row, ...extra }], [])[0].notes?.length);
  }
  for (const status of ["canceled", "awarded"]) {
    const [match] = normalizeOpenCup([{ team1: "A", team2: "B", status, score: { ft: [2, 2], et: [2, 2], p: [3, 4] } }]);
    assert.ok(!match.notes.length);
    assert.ok(!match.penalties);
  }
});

test("a stale penalty pair on an open cup with no score or no winner is not a decision", () => {
  for (const score of [{ p: [4, 2] }, { ft: [1, 1], p: [2, 2] }]) {
    const [match] = normalizeOpenCup([{ team1: "A", team2: "B", score }]);
    assert.ok(!match.notes.length);
    assert.ok(!match.penalties);
    assert.equal(bracketWinner(match), null);
  }
});
