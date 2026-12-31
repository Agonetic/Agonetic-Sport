// The last two dates in the provider's closing round remain unplayed.
// Exercise the public route with the reviewed results from both dates.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createReferenceRoute } from "../src/routes/reference.mjs";

const [sample] = JSON.parse(readFileSync(new URL("./fixtures/malta-standings.json", import.meta.url)));
const { league, clubs, tables, games } = sample;

async function standings(season, played) {
  const fixtures = played.map(([day, h, a, score_home, score_away, status], i) => ({
    id: "m_v" + String(i).padStart(7, "0"), day, season, league_name: league, status, score_home, score_away,
    home_team_id: clubs[h][0], home_name: clubs[h][1], away_team_id: clubs[a][0], away_name: clubs[a][1],
  })).reverse();
  const route = createReferenceRoute(async () => fixtures);
  const url = new URL("https://test.invalid/api/standings");
  url.search = new URLSearchParams({ competition: league, season });
  const result = await route(new Request(url), url.pathname, url.searchParams);
  assert.equal(result.status, 200);
  return (await result.json()).tables;
}

test("Malta's deciding match changes the tied places, never the closing round points or goals", async () => {
  const result = await standings(sample.season, games);
  assert.deepEqual(result.map(t => t.stage), ["clausura", "clausura", "apertura", "apertura"]);
  assert.deepEqual(result.map(t => t.rows.map(r => [clubs.findIndex(c => c[0] === r.id), r.position, r.played, r.wins,
    r.draws, r.losses, r.goalsFor, r.goalsAgainst, r.points])), tables);
});

test("a new season does not inherit a past decision, nor does a table with changed points", async () => {
  const year = new Date().getUTCFullYear() + 1;
  const future = await standings(year + "/" + (year + 1), games.map(([day, ...rest]) =>
    [(Number(day.slice(0, 4)) + year - 2025) + day.slice(4), ...rest]));
  assert.equal(future[1].rows[3].id, clubs[10][0]);
  const changed = structuredClone(games);
  changed.find(g => g[0] === "2026-04-30" && g[1] === 9)[3] = 1;
  const result = await standings(sample.season, changed);
  assert.equal(result[1].rows[3].id, clubs[10][0]);
});


test("the decider and the later relegation playoff cannot replace any missing closing fixture", async () => {
  const finals = [["2026-05-05", 10, 9, 2, 3, "finished"], ["2026-05-10", 9, 10, 0, 2, "finished"]];
  const complete = await standings(sample.season, games);
  assert.deepEqual(await standings(sample.season, [...games, ...finals]), complete);
  const accepted = [];
  for (let i = 0; i < games.length; i++) {
    const cut = games.filter((_, n) => n !== i);
    try {
      await standings(sample.season, [...cut, ...finals]);
      accepted.push(i);
    } catch (e) {
      assert.equal(e.status, 404);
    }
  }
  assert.deepEqual(accepted, []);
  await assert.rejects(standings(sample.season, games.slice(0, -1)), e => e.status === 404);
});
