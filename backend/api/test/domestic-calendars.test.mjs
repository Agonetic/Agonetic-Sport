// The existing one-stage response is also used for a verified three- or
// four-leg season that has no final group (as in the older Swiss seasons).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createReferenceRoute } from "../src/routes/reference.mjs";

const samples = JSON.parse(readFileSync(new URL("./fixtures/domestic-calendars.json", import.meta.url)));
async function served({league,season,clubs,games,totals}, current = null) {
  const fixtures = games.map(([day,h,a,score_home,score_away,status],i) => ({
    id:"m_v"+String(i).padStart(7,"0"), day, season, league_name:league, status, score_home, score_away,
    home_team_id:clubs[h][0], home_name:clubs[h][1], away_team_id:clubs[a][0], away_name:clubs[a][1],
  })).reverse();
  const original = clubs.map(([id,name],i) => {
    const played = games.filter(g => (g[1]===i || g[2]===i) && (g[5]==="finished" || (totals && g[5]==="awarded")));
    const scores = played.map(g => g[1]===i ? [g[3],g[4]] : [g[4],g[3]]);
    const wins=scores.filter(([a,b])=>a>b).length, draws=scores.filter(([a,b])=>a===b).length;
    const goals_for=scores.reduce((n,[x])=>n+x,0),goals_against=scores.reduce((n,[,x])=>n+x,0);
    return { league_name:league, season, source:"vega", is_current:current, id,name,
      played:played.length, wins, draws, losses:played.length-wins-draws, goals_for, goals_against,
      points:wins*3+draws, position:i+1, difference:goals_for-goals_against };
  }).filter(r => r.played);
  const route = createReferenceRoute(async sql => sql.includes("api.standing_rows") ? original :
    sql.includes("e.team_count") ? fixtures.map(f=>({...f,team_count:String(clubs.length)})) : fixtures);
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

const finals = JSON.parse(readFileSync(new URL("./fixtures/last-rounds.json",import.meta.url)));
for (const sample of finals) {
  const {league,season,games,clubs,tables,reference}=sample;
  test(`${league} ${season} — every stage agrees with ${reference}`,async ()=>{
    const body=await served(sample);
    assert.equal(body.format,"split");
    assert.equal(body.tables.length,tables.length);
    const expected=[...tables.slice(1),tables[0]];
    for (const [i,table] of body.tables.entries()) {
      assert.ok(!table.incomplete);
      assert.deepEqual(table.rows.map(r=>[clubs.findIndex(c=>c[0]===r.id),r.position,r.played,r.wins,r.draws,r.losses,r.goalsFor,r.goalsAgainst,r.points]),expected[i]);
    }
    for (const short of [games.slice(1),games.slice(0,-1),[...games,games.at(-1)]])
      assert.equal((await served({...sample,games:short})).tables[0].incomplete,true);
  });
}

test("a missing current flag does not hide an ongoing season or certify an incomplete past season",async ()=>{
  for (const sample of [...samples,...finals].filter(s=>s.opta || s.league==="l_v0000303" || s.league==="l_v0000308")) {
    if (sample.games.some(g=>g[5]!=="finished" && g[5]!=="awarded")) continue;
    const year=new Date().getUTCFullYear()+1, season=year+"/"+(year+1);
    const size=sample.clubs.length;
    const rounds=sample.league==="l_v0000294" ? size*(size-1) : sample.games.length;
    const games=sample.games.slice(0,rounds).map((g,i)=>i<rounds/2?
      [year+"-01-01",g[1],g[2],g[3],g[4],"finished"] : [year+"-02-01",g[1],g[2],null,null,"not_started"]);
    games.at(-1)[5]="postponed";
    const live={...sample,games,season};
    assert.equal((await served(live)).tables[0].incomplete,undefined,sample.league);
    assert.equal((await served(live,false)).tables[0].incomplete,true);
    assert.equal((await served({...live,games:games.slice(1)})).tables[0].incomplete,true);
    games.at(-2)[0]="2000-01-01";
    assert.equal((await served(live)).tables[0].incomplete,true);
  }
});

test("a former split cannot certify a new season, nor can a repeated pair stand for a missing final game",async ()=>{
  const former = finals.find(s=>s.league==="l_v0000294" && s.tables.length===3);
  const year = new Date().getUTCFullYear()+1;
  assert.equal((await served({...former,season:year+"/"+(year+1)})).tables[0].incomplete,true);
  for (const sample of finals.filter(s=>s.tables.length>1)) {
    const {games}=structuredClone(sample);
    const last=games.at(-1), other=games.findLast(g=>g!==last && g[1]!==last[1] && g[2]!==last[2]);
    [last[1],last[2]]=[other[1],other[2]];
    assert.equal((await served({...sample,games})).tables[0].incomplete,true);
  }
});

const winter = JSON.parse(readFileSync(new URL("./fixtures/winter-break.json",import.meta.url)));
test("a full first half in Kosovo remains provisional only during its own season",async t=>{
  const sample=winter.find(s=>s.league==="l_v0000304");
  const {games,season}=sample;
  const year=Number(season.slice(0,4));
  t.mock.timers.enable({apis:["Date"],now:Date.UTC(year+1,0,1)});
  const body=await served(sample);
  assert.equal(body.tables[0].incomplete,undefined);
  assert.equal(body.format,undefined);
  assert.deepEqual(body.tables[0].rows.map(r=>[r.played,r.points]),sample.totals);
  assert.equal((await served({...sample,games:games.slice(1)})).tables[0].incomplete,true);
  assert.equal((await served(sample,false)).tables[0].incomplete,true);
  t.mock.timers.setTime(Date.UTC(year+1,7,1));
  assert.equal((await served(sample)).tables[0].incomplete,true);
});

test("North Macedonia's ten-team calendar has four meetings per pair, even without an official table",async t=>{
  const sample=winter.find(s=>s.league==="l_v0000308");
  const year=Number(sample.season.slice(0,4));
  t.mock.timers.enable({apis:["Date"],now:Date.UTC(year+1,0,1)});
  assert.equal((await served(sample)).tables[0].incomplete,undefined);
  const completed=structuredClone(sample);
  for(const g of completed.games) if(g[5]==="not_started") g.splice(3,3,1,1,"finished");
  const body=await served(completed,false);
  assert.equal(body.format,"split");
  assert.ok(body.tables[0].rows.every(r=>r.played===36));
  const short=completed.games.slice(0,135);
  assert.equal((await served({...completed,games:short},false)).tables[0].incomplete,true);
});

test("an entire club missing from both calendar and aggregate still counts in the registered field",async ()=>{
  for(const sample of finals.filter(s=>s.opta)) {
    const absent=sample.tables[0].at(-1)[0];
    const games=sample.games.filter(g=>g[1]!==absent && g[2]!==absent);
    assert.equal((await served({...sample,games})).tables[0].incomplete,true,sample.league);
  }
});
