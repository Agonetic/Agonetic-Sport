import test from "node:test";
import assert from "node:assert/strict";
import { cupEditionTable, cupTable } from "../dashboard/frontend/src/services/catalog-client.js";
import { normalizeSupplementalCup, numberedCupRounds } from "../dashboard/frontend/src/services/cup-matches.js";
import { bracketWinner, combineCupLegs } from "../dashboard/frontend/src/services/knockout-bracket.js";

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
