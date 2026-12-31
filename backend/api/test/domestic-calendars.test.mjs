// The existing one-stage response is also used for a verified three- or
// four-leg season that has no final group (as in the older Swiss seasons).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createReferenceRoute } from "../src/routes/reference.mjs";

const samples = JSON.parse(readFileSync(new URL("./fixtures/domestic-calendars.json", import.meta.url)));
async function served({league,season,clubs,games,tables}, current = null) {
  const fixtures = games.map(([day,h,a,score_home,score_away,status],i) => ({
    id:"m_v"+String(i).padStart(7,"0"), day, season, league_name:league, status, score_home, score_away,
    home_team_id:clubs[h][0], home_name:clubs[h][1], away_team_id:clubs[a][0], away_name:clubs[a][1],
  })).reverse();
  const original = clubs.map(([id,name],i) => {
    const played = games.filter(g => (g[1]===i || g[2]===i) && g[5]==="finished");
    const scores = played.map(g => g[1]===i ? [g[3],g[4]] : [g[4],g[3]]);
    const wins=scores.filter(([a,b])=>a>b).length, draws=scores.filter(([a,b])=>a===b).length;
    const goals_for=scores.reduce((n,[x])=>n+x,0),goals_against=scores.reduce((n,[,x])=>n+x,0);
    return { league_name:league, season, source:"vega", is_current:current, id,name,
      played:played.length, wins, draws, losses:played.length-wins-draws, goals_for, goals_against,
      points:wins*3+draws, position:i+1, difference:goals_for-goals_against };
  }).filter(r => r.played);
  const route = createReferenceRoute(async sql => sql.includes("api.standing_rows") ? original : fixtures);
  const url = new URL("https://test.invalid/api/standings");
  url.search = new URLSearchParams({competition:league,season});
  const result = await route(new Request(url),url.pathname,url.searchParams);
  assert.equal(result.status,200);
  return result.json();
}

for(const sample of samples) {
  const {league,season,games,clubs,tables,reference}=sample;
  test(`${league} ${season} — final standings match ${reference}`,async ()=>{
    const body=await served(sample);
    assert.equal(body.tables.length,1);
    const table=body.tables[0];
    assert.ok(!table.incomplete);
    assert.equal(body.format,"split");
    assert.deepEqual(table.rows.map(r=>[clubs.findIndex(c=>c[0]===r.id),r.position,r.played,r.wins,r.draws,r.losses,r.goalsFor,r.goalsAgainst,r.points]),tables[0]);
    const cut=games.filter((_,i)=>i!==games.findIndex(g=>g[5]==="finished"));
    assert.equal((await served({...sample,games:cut})).tables[0].incomplete,true);
  });
}

test("a missing leg, a misplaced home game, or a duplicate cannot turn into a complete future season",async ()=>{
  const sample=structuredClone(samples.find(s=>s.league==="l_v0000303" && s.clubs.length===14 && s.games.every(g=>g[5]==="finished")));
  const year=new Date().getUTCFullYear()+1;
  sample.season=year+"/"+(year+1);
  for(const g of sample.games)g[0]=year+g[0].slice(4);
  assert.equal((await served(sample)).format,"split");
  const duplicate=structuredClone(sample);
  duplicate.games.push(duplicate.games[0]);
  assert.equal((await served(duplicate)).tables[0].incomplete,true);
  const first=sample.games[0];
  [first[1],first[2]]=[first[2],first[1]];
  assert.equal((await served(sample)).tables[0].incomplete,true);
  assert.equal((await served(sample,true)).tables[0].incomplete,undefined);
});
