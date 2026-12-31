// Exercise GET /api/standings against the actual public calendars and the
// unadjusted aggregate, and compare every line with the published results.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createReferenceRoute } from "../src/routes/reference.mjs";

const seasons = JSON.parse(readFileSync(new URL("./fixtures/league-decisions.json", import.meta.url)));

async function standings({ league, season, clubs, games, original }, current = null) {
  const fixtures = games.map(([day, h, a, score_home, score_away, status, has_playoff], i) => ({
    id: "m_v" + String(i).padStart(7, "0"), day, season, has_playoff, team_count: clubs.length, league_name: league, status, score_home, score_away,
    home_team_id: clubs[h][0], home_name: clubs[h][1], away_team_id: clubs[a][0], away_name: clubs[a][1],
  })).reverse();
  const aggregate = original.map(([club,position,played,wins,draws,losses,goals_for,goals_against,points]) => ({
    league_name: league, season, source: "vega", is_current: current, id: clubs[club][0], name: clubs[club][1],
    played, wins, draws, losses, goals_for, goals_against, points, position, difference: goals_for-goals_against,
  }));
  const route = createReferenceRoute(async (sql) => sql.includes("api.standing_rows") ? aggregate : fixtures);
  const url = new URL("https://test.invalid/api/standings");
  url.search = new URLSearchParams({ competition: league, season });
  const result = await route(new Request(url), url.pathname, url.searchParams);
  assert.equal(result.status, 200);
  return result.json();
}

const recovered = JSON.parse(readFileSync(new URL("./fixtures/recovered-seasons.json", import.meta.url)));
for (const sample of [...seasons, ...recovered]) {
  const { league, season, clubs, tables, reference } = sample;
  test(`${league} ${season} — decisions and final ranks agree with ${reference}`, async () => {
    const body = await standings(sample);
    const [regular, ...groups] = tables;
    assert.equal(body.tables.length, tables.length);
    for (const [i, expected] of [...groups, regular].entries()) {
      const t = body.tables[i];
      assert.ok(!t.incomplete);
      assert.deepEqual(t.rows.map(r => [clubs.findIndex(c => c[0] === r.id), r.position, r.played, r.wins,
        r.draws, r.losses, r.goalsFor, r.goalsAgainst, r.points]), expected);
    }
    if (sample.name) assert.equal(body.tables[0].name, sample.name);
    const cut = { ...sample, games: sample.games.slice(1) };
    if (sample.league === "l_v0000314") {
      // The title game cannot fill a missing group fixture.
      const [,home,away] = sample.games.at(-1);
      const games = sample.games.filter(([,a,b,,,,final]) => final || ![home,away].includes(a) || ![home,away].includes(b));
      await assert.rejects(standings({ ...sample, games }), e => e.status === 404);
      await assert.rejects(standings({ ...cut, games: cut.games.slice(0, -1) }), e => e.status === 404);
      return;
    }
    if (recovered.includes(sample)) {
      assert.equal((await standings(cut)).tables[0].incomplete, true);
      return;
    }
    if (groups.length) {
      await assert.rejects(standings(cut), (e) => e.status === 404);
    } else {
      assert.equal((await standings(cut)).tables[0].incomplete, true);
    }
  });
}

test("a missing award score, a points deduction or another inconsistent result cannot be inferred", async () => {
  const sample = seasons.find(s => s.league === "l_1Isor4");
  for (const change of [
    s => { s.games.find(g => g[5] === "awarded")[3] = null; },
    s => { s.original[0][8] -= 2; },
    s => { s.games[0][3]++; },
  ]) {
    const changed = structuredClone(sample);
    change(changed);
    assert.equal((await standings(changed)).tables[0].incomplete, true);
  }
});

test("cancelled games never replace unplayed results in another phase", async () => {
  const sample = structuredClone(seasons.find(s => s.league === "l_v0000286"));
  sample.games.at(-1).splice(3, 3, null, null, "canceled");
  await assert.rejects(standings(sample), (e) => e.status === 404);
});

test("a future campaign with upcoming fixtures cannot be closed by a historical rule", async () => {
  const sample = structuredClone(seasons.find(s => s.league === "l_v0000324"));
  const y = new Date().getUTCFullYear()+1;
  sample.season = y + "/" + (y+1);
  for (const g of sample.games) {
    g[0] = (Number(g[0].slice(0,4)) + y-2025) + g[0].slice(4);
    if (g[5] === "canceled") g[5] = "not_started";
  }
  const body = await standings(sample);
  assert.equal(body.tables[0].rows.length, sample.original.length);
  assert.ok(!body.tables[0].incomplete);
});


test("the first game of a group cannot replace the void league game between the same clubs", async () => {
  const sample = structuredClone(seasons.find(s => s.league === "l_v0000286"));
  const [first, ...groups] = sample.tables;
  const n = first.length * (first.length - 1);
  const former = sample.games.slice(0, n).find(g => g[5] === "canceled");
  former.splice(3, 3, 1, 0, "finished");
  const next = sample.games[n];
  sample.games.slice(0,n).find(g => g[1] === next[1] && g[2] === next[2]).splice(3, 3, null, null, "canceled");
  const body = await standings(sample);
  assert.equal(body.tables.length, groups.length + 1);
  assert.equal(body.tables.at(-1).rows.reduce((s, r) => s + r.played, 0), 2 * (n - 1));
  sample.games.pop();
  await assert.rejects(standings(sample), (e) => e.status === 404);
});

test("future fixtures cannot mask a gap in either a live or an old league", async () => {
  const sample = structuredClone(seasons.find(s => s.league === "l_v0000324"));
  const y = new Date().getUTCFullYear()+1;
  for (const g of sample.games) {
    if (g[5] !== "canceled") continue;
    g[0] = y + g[0].slice(4);
    g[5] = "not_started";
  }
  assert.equal((await standings(sample)).tables[0].incomplete, true);
  sample.season = y + "/" + (y+1);
  sample.games.splice(sample.games.findIndex(g => g[5] === "not_started"),1);
  assert.equal((await standings(sample)).tables[0].incomplete, true);
});

test("neither a truncated nor a repeated group can supply the missing return leg", async () => {
  const sample = structuredClone(seasons.find(s => s.league === "l_v0000286"));
  const n = sample.clubs.length * (sample.clubs.length - 1);
  const former = sample.games.slice(0, n).find(g => g[5] === "canceled");
  former.splice(3, 3, 1, 0, "finished");
  const next = sample.games[n];
  sample.games.slice(0, n).find(g => g[1] === next[1] && g[2] === next[2]).splice(3, 3, null, null, "canceled");
  for (const games of [sample.games.slice(0, n + 1), [...sample.games, sample.games.at(-1)]]) {
    await assert.rejects(standings({ ...sample, games }), e => e.status === 404);
  }
});

test("Slovenian final ties use away goals in the meetings before overall difference and away goals", async () => {
  const y = new Date().getUTCFullYear()+1;
  for (const direct of [true, false]) {
    const games = [];
    function pair(h, a, x, z) {
      for (let i=0; i<2; ++i) games.push([y+"-07-"+String(games.length+1).padStart(2,"0"),h,a,x,z,"finished"]);
    }
    pair(0,1,0,0);
    pair(1,0,Number(direct),Number(direct));
    pair(0,2,1,0);
    pair(2,0,0,direct ? 1 : 3);
    pair(1,2,direct ? 2 : 3,0);
    pair(2,1,0,direct ? 2 : 1);
    const sample = {
      league: "l_v0000324", season: y+"/"+(y+1), games,
      clubs: [["t_v0000001","A"],["t_v0000002","B"],["t_v0000003","C"]],
      original: [
        [1,1,8,4,4,0,direct ? 10 : 8,direct ? 2 : 0,16],
        [0,2,8,4,4,0,direct ? 6 : 8,direct ? 2 : 0,16],
        [2,3,8,0,0,8,0,direct ? 12 : 16,0],
      ],
    };
    const t = (await standings(sample, false)).tables[0];
    assert.ok(!t.incomplete);
    assert.deepEqual(t.rows.map(r => [r.name,r.position]), [["A",1],["B",2],["C",3]]);
  }
});
