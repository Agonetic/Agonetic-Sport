// Feed the public handler a calendar spanning both histories, but only the
// partial aggregate of the native edition. The expected rows are independently
// recorded in the linked season reports. Index 0 is the club, followed by
// position, games, wins, draws, defeats, goals for, goals against and points.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createReferenceRoute } from "../src/routes/reference.mjs";

const seasons = JSON.parse(readFileSync(new URL("./fixtures/archive-leagues.json", import.meta.url)));

async function standings({ league, season, clubs, games }, shared = true) {
  const fixtures = games.map(([day, h, a, score_home, score_away, status = "finished"], i) => ({
    id: "m_v" + String(i).padStart(7, "0"), day, season, league_name: league, status, score_home, score_away,
    home_team_id: clubs[h][0], home_name: clubs[h][1], away_team_id: clubs[a][0], away_name: clubs[a][1],
    has_archive_matches: shared, team_count: String(clubs.length),
  })).reverse();
  const partial = clubs.slice(1).map(([id, name], i) => ({
    league_name: league, season, source: "vega", is_current: null, id, name, position: i + 1,
    played: 1, wins: 0, draws: 1, losses: 0, goals_for: 0, goals_against: 0, difference: 0, points: 1,
  }));
  const route = createReferenceRoute(async (sql) => sql.includes("api.standing_rows") ? partial : fixtures);
  const url = new URL("https://test.invalid/api/standings");
  url.search = new URLSearchParams({ competition: league, season });
  const result = await route(new Request(url), url.pathname, url.searchParams);
  assert.equal(result.status, 200);
  return result.json();
}

for (const sample of seasons) {
  const { league, season, clubs, tables, reference } = sample;
  test(`${league} ${season} — ranks including the shared games agree with ${reference}`, async () => {
    const body = await standings(sample);
    const [regular, ...groups] = tables;
    assert.equal(body.tables.length, tables.length);
    for (const [i, expected] of [...groups, regular].entries()) {
      const t = body.tables[i];
      assert.ok(!t.incomplete);
      assert.deepEqual(t.rows.map(r => [clubs.findIndex(c => c[0] === r.id), r.position, r.played, r.wins,
        r.draws, r.losses, r.goalsFor, r.goalsAgainst, r.points]), expected);
    }
    const cut = await standings({ ...sample, games: sample.games.slice(1) });
    assert.ok(cut.tables.every(t => t.incomplete));
  });
}

test("a season without any reviewed match links keeps the existing verification", async () => {
  const season = seasons.find(s => s.league === "l_214sqK");
  assert.ok((await standings(season, false)).tables[0].incomplete);
});

test("an entire missing club cannot turn the rest into a smaller complete league", async () => {
  for (const season of seasons.filter(s => s.league === "l_214sqK")) {
    const games = season.games.filter(([, h, a]) => h !== 0 && a !== 0);
    const body = await standings({ ...season, games });
    assert.equal(body.tables[0].incomplete, true);
  }
});
