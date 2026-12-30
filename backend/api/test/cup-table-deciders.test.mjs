// Read the same numbered cup through the site's first choice, its fallback and the edition snapshot.
// The score on the pitch, the shoot-out and the winner over two legs are separate facts.
import { test } from "node:test";
import assert from "node:assert/strict";
import pg from "pg";
import { get, skip } from "./context.mjs";
import { normalizeSupplementalCup, numberedCupRounds } from "../../../dashboard/frontend/src/services/cup-matches.js";
import { bracketWinner, combineCupLegs } from "../../../dashboard/frontend/src/services/knockout-bracket.js";

test("a shoot-out correction reaches every cup table and advances the winner in first-leg order", { skip }, async () => {
  const folder = "AUT_CUP_ofb-cup";
  const index = (await get("/api/cup-index?kind=supplemental")).body;
  const { competition_id: id, season } = index.competitions.find((c) => c.folder === folder);
  const query = new URLSearchParams({ competition: id, season });
  const paths = [`/api/cups/edition?${query}`, `/api/cup-snapshot?kind=edition&${query}`,
    "/api/cup-table?" + new URLSearchParams({ competition: folder, season, kind: "results" })];
  const owner = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await owner.connect();
  try {
    // Two pairs in one numbered round, then a single final. Only the return of the first tie
    // goes to kicks, after a 2-1 win for each home side. A direct shoot-out follows a 0-0 final.
    const { rows } = await owner.query(
      `INSERT INTO core.matches (competition_season_id, season_id, match_date, archive_position, round_id,
         home_team_name, away_team_name, status, home_score, away_score, source)
       SELECT cs.id, cs.season_id, make_date(cs.season_id, 10, 1) + x.day, 100 + x.n, r.id,
              x.home, x.away, 'finished', x.h, x.a, 'opta'
       FROM core.competition_seasons cs
       CROSS JOIN (VALUES (1, 0, '1', 'Aster', 'Boreal', 2, 1), (2, 0, '1', 'Cobalt', 'Delta', 1, 0),
                          (3, 7, '1', 'Boreal', 'Aster', 2, 1), (4, 7, '1', 'Delta', 'Cobalt', 0, 0),
                          (5, 14, '4', 'Aster', 'Cobalt', 0, 0)) x(n, day, gw, home, away, h, a)
       JOIN core.rounds r ON r.name = x.gw AND r.competition_season_id = cs.id
       WHERE cs.cup_key = $1 RETURNING id, archive_position`,
      [`open-matchday:${folder}:${season}`],
    );
    assert.equal(rows.length, 5);
    const game = (n) => rows.find((r) => r.archive_position === 100 + n).id;
    // A partial pair, a level pair and stale kicks on an awarded match cannot decide a tie.
    await owner.query(
      `UPDATE core.matches SET home_penalty_score = k.h, away_penalty_score = k.a,
         status = CASE WHEN id = $3 THEN 'awarded' ELSE status END
       FROM (VALUES ($1::int, 2, NULL), ($2::int, 4, 4), ($3::int, 4, 2)) k(mid, h, a)
       WHERE id = k.mid`, [game(1), game(2), game(4)]);
    const before = await Promise.all(paths.map((path) => get(path)));
    for (const { response, body } of before) {
      assert.equal(response.status, 200);
      assert.ok((body.results ?? body).every((r) => !("penalties" in r)));
    }
    await owner.query(
      `UPDATE core.matches SET home_penalty_score = k.h, away_penalty_score = k.a
       FROM (VALUES ($1::int, 3, 4), ($2::int, 0, 3)) k(mid, h, a) WHERE id = k.mid`, [game(3), game(5)]);

    for (const [i, path] of paths.entries()) {
      const { response, body } = await get(path, { "if-none-match": before[i].response.headers.get("etag") });
      assert.equal(response.status, 200, path);
      const results = body.results ?? body;
      assert.deepEqual(results.map(({ penalties, ...other }) => other), before[i].body.results ?? before[i].body);
      assert.deepEqual(results.filter((r) => "penalties" in r).map((r) => [r.home, r.ft_result, r.penalties]),
        [["Boreal", "H", [3, 4]], ["Aster", "D", [0, 3]]], path);

      const matches = normalizeSupplementalCup(results.slice(-5), []);
      assert.deepEqual(matches.find((m) => m.home === "Boreal").notes, ["tirs au but 3 – 4"]);
      const ties = combineCupLegs(numberedCupRounds(matches));
      const semi = ties.find((m) => m.away === "Boreal"), final = ties.find((m) => m.roundName === "Final");
      assert.deepEqual([semi.score, semi.penalties, bracketWinner(semi)], [[3, 3], [4, 3], "aster"]);
      assert.deepEqual([final.score, final.penalties, bracketWinner(final)], [[0, 0], [0, 3], "cobalt"]);
    }
    // Regulation alone is not proof of extra time. Neither is an incomplete pair
    // or a numerical contradiction. Kicks can follow the 90 minutes directly.
    const previous = await Promise.all(paths.map((path) => get(path)));
    await owner.query(
      `UPDATE core.matches SET home_score_90 = 1, away_score_90 = 1, home_score_et = k.h, away_score_et = k.a
       FROM (VALUES ($1::int, 2, NULL), ($2::int, 2, 1), ($3::int, 2, 1), ($4::int, 0, 0)) k(mid, h, a)
       WHERE id = k.mid`, [game(1), game(2), game(3), game(4)]);
    for (const [i, path] of paths.entries()) {
      const { response, body } = await get(path, { "if-none-match": previous[i].response.headers.get("etag") });
      assert.equal(response.status, 200, path);
      const results = body.results ?? body;
      assert.deepEqual(results.filter((r) => r.extra_time).map((r) => [r.home, r.regulation, r.extra_time, r.penalties]),
        [["Boreal", [1, 1], [2, 1], [3, 4]]], path);
      const matches = normalizeSupplementalCup(results.slice(-5), []);
      assert.deepEqual(matches.find((r) => r.home === "Boreal").notes, ["après prolongation", "tirs au but 3 – 4"]);
      assert.deepEqual(matches.find((r) => r.home === "Aster" && r.away === "Cobalt").notes, ["tirs au but 0 – 3"]);
    }
  } finally {
    await owner.end();
  }
});
