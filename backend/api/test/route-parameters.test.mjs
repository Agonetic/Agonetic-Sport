import assert from "node:assert/strict";
import test from "node:test";
import * as http from "../src/http.mjs";
import * as publication from "../src/publication.mjs";
import { createCupRoute } from "../src/routes/cups.mjs";
import { parseHomeRead } from "../src/routes/home.mjs";
import { fixturePage } from "../src/routes/matches.mjs";
import { createPartitionRoute } from "../src/routes/partition.mjs";
import { createRankingRoute } from "../src/routes/rankings.mjs";
import { createReferenceRoute } from "../src/routes/reference.mjs";
import { createSupportRoute } from "../src/routes/support.mjs";

test("reject malformed query strings before bad values, and bad values before missing fields", () => {
  const spec = { season: /^\d{4}$/, year: /^\d{4}$/ };
  const parse = (query) => http.validate(new URLSearchParams(query), spec, true);
  for (const extra of ["extra=1", "season=2026", "year=%00", "year=" + "x".repeat(2049)])
    assert.throws(() => parse("season=bad&" + extra), { status: 400, message: "Paramètres invalides." });
  for (const query of ["season=", "year=bad"])
    assert.throws(() => parse(query), { status: 400, message: "Paramètre invalide." });
  assert.throws(() => parse("year=2026"), { status: 400, message: "Paramètre manquant." });
  assert.deepEqual(parse("year=2026&season=2025"), { year: "2026", season: "2025" });
});

test("a season may be omitted on the standings, and a missing cup index kind still means unavailable", async () => {
  const read = async () => assert.fail("unexpected read");
  const versioned = (_req, _params, _spec, build) => build(read);
  const call = (create, path, query) => create(read, { versioned })(null, path, new URLSearchParams(query));
  for (const [route, path, query] of [
    [createCupRoute, "/api/cups/edition", "season=2026"],
    [createCupRoute, "/api/cup-table", "competition=FRA_cup&season=2026"],
    [createCupRoute, "/api/cup-snapshot", "competition=l_a1b2c3&kind=native"],
    [createReferenceRoute, "/api/matchdays", "competition=l_a1b2c3"],
    [createRankingRoute, "/api/rankings/associations"],
    [createRankingRoute, "/api/rankings/club"],
    [createSupportRoute, "/api/coach-portrait"],
  ]) await assert.rejects(call(route, path, query), { status: 400, message: "Paramètre manquant." }, path);
  for (const query of ["", "kind=worker"])
    await assert.rejects(call(createCupRoute, "/api/cup-index", query), { status: 404, message: "Donnée indisponible." });

  const reads = [];
  const standings = createReferenceRoute(async (_sql, values) => {
    reads.push(values);
    return [];
  });
  await assert.rejects(standings(null, "/api/standings", new URLSearchParams("competition=l_a1b2c3")), { status: 404 });
  assert.deepEqual(reads, [["l_a1b2c3", null]]);
});

test("count submitted entries before sorting and removing repeated identifiers", async () => {
  const personal = (players) => parseHomeRead(new URLSearchParams({ season: "2026", personalPlayers: players.join(",") }), { personal: true });
  const players = ["p_v1234567", ...Array(99).fill("p_a12345")];
  assert.deepEqual(personal(players).personalPlayers, ["p_a12345", "p_v1234567"]);
  assert.throws(() => personal([...players, players[0]]), { status: 400, message: "Favoris invalides." });
  const read = async () => assert.fail("unexpected read");
  const invalid = { status: 400, message: "Identifiants invalides." };
  const query = new URLSearchParams({ team: Array(9).fill("t_v1234567").join(",") });
  await assert.rejects(createPartitionRoute(read)(null, "/api/scouting/routes", query), invalid);
  await assert.rejects(fixturePage(null, new URLSearchParams("seasons=2025,2026,2025"), read), invalid);
});

test("club and player directories use the last year of the season at the UTC rollover", () => {
  const boundary = Date.UTC(2027, 0, 1);
  for (const season of ["2026", "2025/2026"]) {
    assert.equal(publication.seasonTtl(season, boundary - 1), 120);
    assert.equal(publication.seasonTtl(season, boundary), 3600);
  }
  assert.equal(publication.seasonTtl("2026/2027", boundary), 120);
});
