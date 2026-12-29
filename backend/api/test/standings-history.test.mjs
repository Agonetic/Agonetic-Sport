// The public calendar and standings on 28 December 2026, without artwork or redundant data.
// The request goes through the real HTTP handler. The two database reads use the captured rows.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createReferenceRoute } from "../src/routes/reference.mjs";

const data = JSON.parse(readFileSync(new URL("./fixtures/standings-history.json", import.meta.url)));
function edition(name) {
  const { league, season, teams, games, rows, published } = data[name];
  const fixtures = games.map(([day, h, a, score_home, score_away, status = "finished"], n) => ({
    id: "m_" + String(n).padStart(6, "0"), day, season, league_name: name, status,
    home_team_id: teams[h][0], home_name: teams[h][1], away_team_id: teams[a][0], away_name: teams[a][1], score_home, score_away,
  }));
  const records = (rows ?? teams.map((_, n) => [n, n + 1])).map(([i, position, played, wins, draws, losses, goals_for, goals_against, points]) => ({
    league_name: name, is_current: false, season, source: "vega", id: teams[i][0], name: teams[i][1],
    position, played, wins, draws, losses, goals_for, goals_against, points, difference: goals_for - goals_against,
  }));
  return { league, season, fixtures, records, teams, published };
}

async function get({ league, season, records, fixtures }) {
  const route = createReferenceRoute(async (sql) => sql.includes("api.standing_rows") ? records : fixtures);
  const url = new URL("https://example.test/api/standings");
  url.search = new URLSearchParams({ competition: league, season });
  const result = await route(new Request(url), url.pathname, url.searchParams);
  return result.json();
}

test("all Turkish clubs match the federation's order and sanctions, without recounting the promotion ties", async () => {
  // https://www.tff.org/default.aspx?pageID=1731 and https://www.tff.org/default.aspx?pageID=1772
  for (const year of [2024, 2025]) {
    const sample = edition("1. Lig " + year);
    const { tables: [{ rows }] } = await get(sample);
    assert.deepEqual(rows.map((r) => [r.id, r.position, r.played, r.points]),
      sample.published.map(([i, p], n) => [sample.teams[i][0], n + 1, 38, p]));
    const official = await get({ ...sample, records: sample.records.map((r) => ({ ...r, source: "sportscore" })) });
    assert.deepEqual(official.tables[0].rows.map((r) => [r.id, r.position, r.points]), sample.records.map((r) => [r.id, r.position, r.points]));
  }
});

test("USL direct results then conference points per game precede total wins", async () => {
  // https://www.uslchampionship.com/news_article/show/1322010 and /1349183
  for (const [season, first, second] of [
    [2024, "Indy Eleven", "Rhode Island"], [2024, "Pittsburgh Riverhounds", "North Carolina"],
    [2025, "Sacramento Republic", "New Mexico United"], [2025, "Pittsburgh Riverhounds", "Hartford Athletic"],
    [2025, "Phoenix Rising", "San Antonio"], [2025, "Las Vegas Lights", "Birmingham Legion"],
  ]) {
    const { tables: [{ rows }] } = await get(edition("USL " + season));
    const rank = (name) => rows.find((r) => r.name === name).position;
    assert.ok(rank(first) < rank(second), first + " before " + second);
  }
});

test("derived MLS rankings are consistent at the API boundary, even before the competition component loads", async () => {
  const records = [
    { id: "t_aaaaaa", name: "One", points: 67, wins: 19, position: 1 },
    { id: "t_bbbbbb", name: "Two", points: 67, wins: 21, position: 2 },
    { id: "t_cccccc", name: "Three", points: 65, wins: 20, position: 3 },
  ].map((r) => ({ ...r, league_name: "MLS", source: "vega", played: 34, season: "2025", is_current: false }));
  const body = await get({ league: "l_0eg6C9", season: "2025", records, fixtures: [] });
  assert.deepEqual(body.tables[0].rows.map((r) => [r.name, r.position]), [["Two", 1], ["One", 2], ["Three", 3]]);
});

test("head-to-head, away goals and first-stage places apply only to the appropriate phase", async () => {
  for (const [key, stage, positions] of [
    // Both direct games were draws. Art. 22 then uses overall GD (-9 vs -10).
    // Art. 24 confirms the seeds by pairing 11 vs 16 and 12 vs 15 in round 31.
    // https://www.superliga.rs/wp-content/uploads/2025/06/SLS-Propozicije-25-26.pdf#page=7
    ["Serbia 2025", "regular", { t_3cFDTA: 11, t_1YGq6m: 12 }],
    ["Serbia 2025", "playoffs", { t_3cFDTA: 13, t_1YGq6m: 14 }],
    ["Austria 2021", "playoffs", { t_3GNEpw: 9, t_34FD4Z: 10 }],
    ["Belgium 2022", "playoffs", { t_0xsWjs: 7, t_0wF6Y2: 8 }],
  ]) {
    const rows = (await get(edition(key))).tables.filter((t) => t.stage === stage).flatMap((t) => t.rows);
    for (const [id, rank] of Object.entries(positions)) assert.equal(rows.find((r) => r.id === id)?.position, rank, key + " " + id);
  }
});

test("the historical group reconstruction never replaces the live standings or substitutes a European decider", async () => {
  const sample = edition("Austria 2021");
  assert.equal((await get({ ...sample, records: sample.records.map((r) => ({ ...r, is_current: true })) })).format, undefined);
  assert.equal((await get(sample)).format, "split");
  const league = sample.fixtures.slice(0, 192);
  assert.deepEqual((await get({ ...sample, fixtures: league })).tables, (await get(sample)).tables);
  for (const game of league.slice(132)) {
    const fixtures = sample.fixtures.filter((g) => g !== game);
    const missing = await get({ ...sample, fixtures });
    assert.ok(!missing.format && missing.tables[0].incomplete, game.id);
  }
});

test("a missing or duplicated ordered fixture invalidates even a level historical league, never a current or official table", async () => {
  const sample = edition("1. Lig 2024");
  sample.league = "l_1W6idJ";
  sample.fixtures = sample.fixtures.slice(0, 380);
  assert.ok(!(await get(sample)).tables[0].incomplete);
  const hole = sample.fixtures.slice(1);
  const duplicated = [{ ...sample.fixtures[1], id: "m_other0" }, ...hole];
  for (const fixtures of [hole, duplicated]) {
    assert.equal((await get({ ...sample, fixtures })).tables[0].incomplete, true);
    for (const extra of [{ is_current: true }, { source: "sportscore" }]) {
      const current = await get({ ...sample, fixtures, records: sample.records.map((r) => ({ ...r, ...extra })) });
      assert.ok(!current.tables[0].incomplete);
    }
  }
});

test("the read protects stored tables too, including legacy groups beside the full league", async () => {
  const teams = ["A", "B", "C", "D"];
  const fixtures = [[0, 1], [2, 3], [0, 2], [1, 3], [0, 3], [1, 2]].map(([home, away], i) => ({
    home_team_id: teams[home], away_team_id: teams[away], home_name: teams[home], away_name: teams[away],
    id: "m_" + i, status: i === 5 ? "awarded" : "finished", day: "2026-01-0" + (i + 1), score_home: 1, score_away: 0,
  }));
  const rows = teams.map((id, i) => ({
    league_name: "League", source: "sportscore", season: "2026", is_current: true, id, name: id,
    group_name: "League", position: i + 1, wins: 3 - i, losses: i, draws: 0, played: 3, points: 3 * (3 - i) - Number(i === 0),
    goals_for: 3 - i, goals_against: i, difference: 3 - 2 * i,
  }));
  const groups = rows.map((r, i) => ({ ...r, group_name: i < 2 ? "Winner" : "Other" }));
  groups[0].goals_against += 400;
  groups[0].difference -= 400;
  const sample = { league: "l_1TTHxD", season: "2026", fixtures, records: [...groups, ...rows] };
  const winner = (await get(sample)).tables.find((t) => t.name === "Winner");
  const [a] = winner.rows;
  assert.deepEqual([a.goalsFor, a.goalsAgainst, a.difference, a.points, a.position], [3, 0, 3, 8, 1]);
  assert.equal(winner.goalsSource, "fixtures");
  const incomplete = await get({ ...sample, fixtures: fixtures.slice(1) });
  assert.deepEqual(incomplete.tables.map((t) => t.name), ["League"]);
});

test("the historical guard works on a future edition and a four-meeting calendar", async () => {
  const sample = edition("1. Lig 2024");
  const season = "2032/2033";
  const fixtures = sample.fixtures.slice(0, 380).map((m) => ({ ...m, season }));
  const records = sample.records.map((r) => ({ ...r, season }));
  const four = {
    league: "l_v0000324", season,
    fixtures: [...fixtures, ...fixtures.map((m) => ({ ...m, id: "n_" + m.id }))],
    records: records.map((r) => ({ ...r, played: r.played * 2, wins: r.wins * 2, draws: r.draws * 2, losses: r.losses * 2,
      goals_for: r.goals_for * 2, goals_against: r.goals_against * 2, difference: r.difference * 2, points: r.points * 2 })),
  };
  assert.ok(!(await get(four)).tables[0].incomplete);
  assert.ok((await get({ ...four, fixtures: four.fixtures.slice(1) })).tables[0].incomplete);
});

test("ranking never reapplies a recorded sanction, or invents one for the following campaign", async () => {
  const sample = edition("1. Lig 2025");
  const id = "t_2BN91f";
  const points = async (rows) => (await get({ ...sample, records: rows })).tables[0].rows.find((r) => r.id === id).points;
  assert.equal(await points(sample.records), -57);
  assert.equal(await points(sample.records.map((r) => r.id === id ? { ...r, points: -57 } : r)), -57);
  assert.equal(await points(sample.records.map((r) => ({ ...r, season: "2030/2031" }))), 6);
});

test("an archive without a scored calendar keeps the stored group response unchanged", async () => {
  const sample = edition("Austria 2021");
  const expected = await get({ ...sample, records: sample.records.map((r) => ({ ...r, is_current: true })) });
  for (const fixtures of [[], sample.fixtures.map((f) => ({ ...f, status: "not_started", score_home: null, score_away: null }))]) {
    const stored = await get({ ...sample, fixtures });
    assert.deepEqual(stored, expected);
  }
});
