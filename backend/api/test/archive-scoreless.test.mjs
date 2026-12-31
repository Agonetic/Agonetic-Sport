// The scorers archive has no row for a scoreless tie. A verified native
// decision should be listed once, with no attributed or invented goal.
import { after, before, test } from "node:test";
import assert from "node:assert/strict";
import pg from "pg";
import { get, skip, context } from "./context.mjs";
import { createHandler } from "../src/handler.mjs";

const year = new Date().getUTCFullYear() + 1;
const label = year + "/" + (year + 1);
const url = "/api/read/archive?season=" + label;
const cup = url + "&competition=g:local-cup";
const href = (path) => "https://api.test" + path;
const query = async (path) => {
  const { response, body } = await get(path);
  assert.equal(response.status, 200, JSON.stringify(body?.error));
  return body;
};
let db;
const write = (sql, values) => db.query(sql, values);
const stamps = async () => (await write("SELECT id,xmin::text,updated_at FROM core.matches WHERE season_id=$1 AND id BETWEEN 96500 AND 96599 ORDER BY id", [year])).rows;

before(async () => {
  if (skip) return;
  db = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await db.connect();
  await write(`
    INSERT INTO core.seasons(id,label) VALUES (${year},'${label}') ON CONFLICT DO NOTHING;
    SELECT core.ensure_season_partitions(${year});
    INSERT INTO core.competitions(id,name,kind) VALUES (9651,'Cup','cup'),(9652,'Other','league');
    INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label,is_current,archive_key,archive_name,archive_country,archive_position)
      VALUES (9651,9651,${year},'${label}',false,'g:local-cup','Cup','France',0),
             (9652,9652,${year},'${label}',false,'league','Other','France',1);
    INSERT INTO core.teams(id,name) SELECT i, CASE WHEN i=9653 THEN 'Chamalières' ELSE 'Squad '||i END FROM generate_series(9651,9664) i;
    INSERT INTO core.matches(id,competition_season_id,season_id,source,status,match_date,home_team_id,away_team_id,
                   home_score,away_score,archive_key,archive_position)
      VALUES (96501,9651,${year},'worldclub','finished','${year}-08-15',9651,9652,2,1,'g:one',0),
             (96502,9652,${year},'vega','finished','${year}-08-11',9661,9662,3,1,'r:two',1),
             (96503,9651,${year},'worldclub','finished','${year}-08-09',9659,9660,1,1,'g:three',2);
    INSERT INTO core.match_events(season_id,match_id,seq,event_type,minute,team_id,player_name,source_minute,score_home,score_away)
      VALUES (${year},96501,1,'goal',8,9651,'Buteur','8',1,0),(${year},96503,1,'goal',11,9659,'Other','11',1,0);
    INSERT INTO core.matches(id,competition_season_id,season_id,source,status,match_date,home_team_id,away_team_id,home_score,away_score,
                                home_score_90,away_score_90,home_penalty_score,away_penalty_score)
      VALUES (96504,9651,${year},'opta','finished','${year}-08-11',9653,9654,0,0,0,0,5,4),
             (96505,9651,${year},'opta','finished','${year}-08-11',9655,9656,0,0,0,0,4,2),
             (96506,9651,${year},'opta','finished','${year}-08-03',9657,9658,0,0,0,0,5,6),
             (96507,9651,${year},'opta','finished','${year}-08-09',9659,9660,1,1,1,1,4,2),
             (96508,9652,${year},'opta','finished','${year}-08-28',9659,9660,0,0,0,0,4,2);
    INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) SELECT 'match','opta','native-'||i,i FROM generate_series(96504,96508) i;
    INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) SELECT 'team','opta','club-'||i,i FROM generate_series(9651,9664) i;
    INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES ('competition','opta','local-cup',9651);
    INSERT INTO ops.family_provenance(match_id,family,provider) SELECT i,'summary','opta' FROM generate_series(96504,96508) i;
    INSERT INTO ops.identity_baseline_keys(entity_type,provider,provider_key,entity_id,is_current,withheld,redirected)
      SELECT entity_type,provider,provider_key,entity_id,true,false,false FROM core.provider_ids WHERE provider='opta'
        AND (entity_id BETWEEN 9651 AND 9664 OR entity_id BETWEEN 96504 AND 96508);
  `);
});
after(async () => db?.end());
const list = (body) => body.data.matches.map((m) => m.key);
const a = "m_v0096504", b = "m_v0096505", c = "m_v0096506";

test("the archive includes scoreless decisions before filtering, paging and searching, without changing its sources", { skip }, async () => {
  const initial = await stamps();
  const season = await query(url);
  assert.deepEqual(list(season), ["g:one", "r:two", a, b, "g:three", c]);
  const all = await query(cup);
  assert.deepEqual(list(all), ["g:one", a, b, "g:three", c]);
  assert.deepEqual(all.data.summary, { matches: 6, results: 6, withGoals: 2, goals: 2, competitions: 2 });
  assert.equal(all.data.competitions[0].matches, 5);
  assert.equal(all.data.competitions[1].matches, 1);
  assert.deepEqual(all.data.matches[1], {
    key: a, competitionId: "g:local-cup", competition: "Cup", country: "France", date: year+"-08-11",
    dateNote: false, round: "", team1: "Chamalières", team2: "Squad 9654", score: [0,0],
    penalties: [5,4], notes: ["tirs au but 5 – 4"], hasGoals: false, goalCount: 0,
  });
  assert.deepEqual(list(await query(cup + "&q=chamalieres")), [a]);
  assert.deepEqual(list(await query(cup + "&q=Buteur")), ["g:one"]);
  assert.deepEqual(list(await query(cup + "&q=absent")), []);
  assert.equal((await get(url + "&match=" + a)).response.status, 404);
  const old = await query(url + "&match=g:one");
  assert.deepEqual(old.data.summary, all.data.summary);
  assert.equal(old.data.match.goals[0].player, "Buteur");
  for (const limit of [1,3,7,50,100]) {
    const collected = [];
    for (let page=1; page<=Math.ceil(5/limit); page++) {
      const current = await query(cup + "&limit=" + limit + "&page=" + page + "&version=" + all.meta.version);
      assert.equal(current.pagination.total, 5);
      assert.deepEqual(current.data.summary, all.data.summary);
      collected.push(...list(current));
    }
    assert.deepEqual(collected, list(all));
  }
  assert.deepEqual(list(await query(cup + "&page=999&limit=3")), ["g:three", c]);
  assert.deepEqual(await stamps(), initial);
  assert.equal((await write("SELECT count(*)::int AS n FROM api.archive_matches WHERE season_id=$1", [year])).rows[0].n, 3);
});

test("a native score change updates a held page and detail even without an archive revision", { skip }, async () => {
  const first = await get(cup);
  const etag = first.response.headers.get("etag");
  const old = first.body.meta.version;
  const pinned = cup + "&version=" + old;
  const condition = { "if-none-match": etag };
  assert.equal((await get(cup, condition)).response.status, 304);
  const head = await context.handle(new Request(href(cup), { method: "HEAD" }));
  assert.equal(head.headers.get("etag"), etag);
  const detail = await query(url + "&match=g:one");
  try {
    await write("UPDATE core.matches SET away_penalty_score=3 WHERE id=96504");
    const fresh = await get(cup, condition);
    assert.equal(fresh.response.status, 200);
    assert.notEqual(fresh.body.meta.version, old);
    assert.deepEqual(fresh.body.data.matches.find((m) => m.key===a).penalties, [5,3]);
    assert.equal((await get(pinned)).response.status, 409);
    assert.equal((await get(url + "&match=g:one&version=" + detail.meta.version)).response.status, 409);
    for (const path of [cup, url + "&match=g:one"]) {
      let n = 0;
      const serve = createHandler({ read: async (...args) => {
        if (++n===2) await write("UPDATE core.matches SET away_penalty_score=7-away_penalty_score WHERE id=96504");
        return context.reader.read(...args);
      } });
      assert.equal((await serve(new Request(href(path)))).status, 409);
      assert.equal(n, 2);
    }
    await write("UPDATE core.teams SET name='Replacement' WHERE id=9653");
    assert.notEqual((await query(cup)).meta.version, fresh.body.meta.version);
  } finally {
    await write("UPDATE core.teams SET name='Chamalières' WHERE id=9653; UPDATE core.matches SET away_penalty_score=4 WHERE id=96504");
  }
  assert.equal((await query(cup)).meta.version, old);
});

test("each piece of conflicting or missing evidence withdraws only the unsupported decision", { skip }, async () => {
  const clean = await query(cup);
  assert.ok(list(clean).includes(a));
  const guard = async (change, restore) => {
    await write(change);
    try {
      const current = await query(cup);
      assert.deepEqual(list(current), ["g:one", b, "g:three", c], change);
      assert.notEqual(current.meta.version, clean.meta.version);
    } finally { await write(restore); }
  };
  const update = "UPDATE core.matches SET ";
  for (const [changed, prior] of [
    ["home_score_90=NULL,away_score_90=NULL", "home_score_90=0,away_score_90=0"],
    ["home_score_et=0,away_score_et=0", "home_score_et=NULL,away_score_et=NULL"],
    ["date_unverified=true", "date_unverified=NULL"],
    ["home_penalty_score=4", "home_penalty_score=5"],
    ["home_penalty_score=NULL,away_penalty_score=NULL", "home_penalty_score=5,away_penalty_score=4"],
    ["status='canceled'", "status='finished'"],
    ["source='vega'", "source='opta'"],
  ]) {
    await guard(update+changed+" WHERE id=96504", update+prior+" WHERE id=96504");
  }
  for (const key of ["native-96504","club-9654"]) {
    await guard("UPDATE core.provider_ids SET is_current=false WHERE provider_key='"+key+"'",
                "UPDATE core.provider_ids SET is_current=true WHERE provider_key='"+key+"'");
    await guard("UPDATE ops.identity_baseline_keys SET withheld=true WHERE provider_key='"+key+"'",
                "UPDATE ops.identity_baseline_keys SET withheld=false WHERE provider_key='"+key+"'");
  }
  await guard("UPDATE ops.family_provenance SET provider='vega' WHERE match_id=96504",
              "UPDATE ops.family_provenance SET provider='opta' WHERE match_id=96504");
  await guard("INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,reason,candidate_entity_ids) VALUES ('team','opta','alias','Club','verify','{9653}')",
              "DELETE FROM ops.identity_review WHERE provider_key='alias'");
  await guard("INSERT INTO ops.native_identity_conflicts VALUES('team','opta','club-9654',gen_random_uuid(),'{}',now())",
              "DELETE FROM ops.native_identity_conflicts WHERE provider_key='club-9654'");
  await guard(`INSERT INTO core.match_events(season_id,match_id,seq,minute,event_type,team_id) VALUES (${year},96504,1,39,'goal',9653)`,
              "DELETE FROM core.match_events WHERE match_id=96504 AND season_id="+year);
  await guard("INSERT INTO core.match_redirects(old_match_id,match_id) VALUES (96600,96504)",
              "DELETE FROM core.match_redirects WHERE old_match_id=96600");
  for (const [day,h,v,home,away,pk1,pk2] of [[11,9654,9653,0,0,4,5],[12,9653,9661,1,2,null,null],[11,9663,9664,0,0,5,4]]) {
    await guard(`INSERT INTO core.matches(id,competition_season_id,season_id,source,status,match_date,home_team_id,away_team_id,
                  home_score,away_score,home_penalty_score,away_penalty_score)
                  VALUES (96509,9651,${year},'vega','finished','${year}-08-${day}',${h},${v},${home},${away},${pk1},${pk2})`,
      "DELETE FROM core.matches WHERE id=96509");
  }
  assert.equal((await query(cup)).meta.version, clean.meta.version);
});

for (const [label, change, restore] of [
  ["goal at half-time", "UPDATE core.matches SET home_score_ht=1,away_score_ht=0 WHERE id=96504",
    "UPDATE core.matches SET home_score_ht=NULL,away_score_ht=NULL WHERE id=96504"],
  ["decision explicitly marked as played without a shoot-out", "UPDATE core.matches SET decided_on_penalties=false WHERE id=96504",
    "UPDATE core.matches SET decided_on_penalties=NULL WHERE id=96504"],
  ["round belonging to a different edition", `
    INSERT INTO core.rounds(id,competition_season_id,name) VALUES (340210,9652,'Other round');
    UPDATE core.matches SET round_id=340210 WHERE id=96504`,
    "UPDATE core.matches SET round_id=NULL WHERE id=96504; DELETE FROM core.rounds WHERE id=340210"],
  ["pair with ambiguous labels", "UPDATE core.matches SET home_team_name=' Squad 9654 ' WHERE id=96504",
    "UPDATE core.matches SET home_team_name=NULL WHERE id=96504"],
  ["public identifier already in use", "INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES ('match','pitchapi','m_v0096504',96502)",
    "DELETE FROM core.provider_ids WHERE provider_key='m_v0096504'"],
  ["disputed key on another provider", `
    INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES('team','pitchapi','t_sample',9653);
    INSERT INTO ops.provider_links(entity_type,provider,provider_key,entity_id,rule,quarantined_at)
    VALUES('team','pitchapi','t_sample',9664,'alias',now())`,
   "DELETE FROM ops.provider_links WHERE provider_key='t_sample'; DELETE FROM core.provider_ids WHERE provider_key='t_sample'"],
  ["retired key claimed by another club", `
    INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current) VALUES('team','opta','lost',9653,false);
    INSERT INTO ops.provider_link_conflicts(entity_type,provider,provider_key,entity_id,reason) VALUES ('team','opta','lost',9664,'alias')`,
   "DELETE FROM ops.provider_link_conflicts WHERE provider_key='lost'; DELETE FROM core.provider_ids WHERE provider_key='lost'"],
  ...[["Chamalières", "Squad 9654"],["Squad 9654","Chamalières"]].map(([home,away]) => [
    "identical fixture labels despite a conflicting tally and distinct club ids, " + home, `
     INSERT INTO core.matches(id,competition_season_id,season_id,source,status,match_date,home_team_id,away_team_id,home_team_name,away_team_name,
       home_score,away_score,home_penalty_score,away_penalty_score)
     VALUES (96509,9651,${year},'vega','finished','${year}-08-11',9663,9664,'${home}','${away}',0,0,4,3)`,
    "DELETE FROM core.matches WHERE id=96509",
  ]),
]) {
  test("withdraw an unsupported decision on detecting " + label, { skip }, async () => {
    const old = await query(cup);
    await write(change);
    try {
      assert.deepEqual(list(await query(cup)), ["g:one", b, "g:three", c]);
      assert.equal((await get(cup + "&version=" + old.meta.version)).response.status, 409);
    } finally { await write(restore); }
  });
}

test("accept only a reachable tally, even when two distinct verified fixtures have opposite totals", { skip }, async () => {
  try {
    const failures = [];
    for (const [home,away,valid] of [[5,2,false],[6,4,false],[1,12,false],[0,4,false],[0,3,true],[4,1,true],
                                      [4,5,true],[4,2,true],[5,4,true],[6,5,true],[13,12,true]]) {
      await write("UPDATE core.matches SET home_penalty_score=$1,away_penalty_score=$2 WHERE id=96505", [home,away]);
      const actual = list(await query(cup));
      if (actual.includes(b)!==valid || !actual.includes(a)) failures.push([home,away]);
    }
    assert.deepEqual(failures, []);
  } finally { await write("UPDATE core.matches SET home_penalty_score=4,away_penalty_score=2 WHERE id=96505"); }
});

test("query plans on a populated season prune partitions and keep previous rows byte-for-byte", { skip }, async () => {
  const count = 3200;
  await write(`
    INSERT INTO core.matches(id,competition_season_id,season_id,source,status,match_date,home_team_id,away_team_id,
                             home_score,away_score,archive_key,archive_position)
    SELECT 900000+i,9652,${year},'vega','finished',make_date(${year},7,1),9661,9662,3,1,'r:old-'||i,3+i
    FROM generate_series(1,${count}) i;
    ANALYZE core.matches; ANALYZE core.competition_seasons; ANALYZE core.provider_ids;
    CREATE TEMP TABLE old_archive_rows AS SELECT * FROM api.archive_matches WHERE season_id=${year};
  `);
  const initial = await stamps();
  for (const path of [cup, url + "&match=g:one", cup + "&q=chamalieres", "/api/read/archive?season=2015/2016"]) {
    const statements = [];
    const serve = createHandler({ read: async (sql, values, options) => {
      statements.push({ sql, values, options });
      return context.reader.read(sql, values, options);
    } });
    assert.equal((await serve(new Request(href(path)))).status, 200);
    assert.equal(statements.length, 2);
    const season = path.includes(label) ? year : 2015;
    for (const { sql, values, options } of statements) {
      const [report] = await context.reader.read("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, values, options);
      const root = report["QUERY PLAN"][0].Plan;
      assert.equal(root["Temp Written Blocks"], 0);
      assert.ok(root["Shared Read Blocks"] + root["Shared Hit Blocks"] < 160000);
      const observed = new Set();
      const visit = (n) => {
        if (n["Actual Loops"] > 0 && n["Relation Name"]?.startsWith("match_events_")) observed.add(n["Relation Name"]);
        n.Plans?.forEach(visit);
      };
      visit(root);
      if (sql === statements[1].sql || observed.size) {
        assert.deepEqual([...observed], [season === 2015 ? "match_events_archive" : "match_events_s" + season]);
      }
    }
    const { sql, values } = statements[1];
    // Reuse the handler's actual WITH list up to the final result.
    const beforeSelect = sql.slice(0, sql.lastIndexOf("SELECT snap.version"));
    assert.ok(beforeSelect.length > 0 && beforeSelect.length < sql.length - 1);
    const cols = "season_id,match_id,season,key,position,competition_id,competition,country,date,date_unverified,round,team1,team2,"+
      "home_score,away_score,home_score_et,away_score_et,home_penalty_score,away_penalty_score,decided_on_penalties,status,note,is_neutral,goal_count,home_score_90,away_score_90";
    if (season!==year) continue;
    const diff = await write(beforeSelect + `, actual AS (SELECT ${cols} FROM m WHERE key NOT IN ('${a}','${b}','${c}'))
      (TABLE actual EXCEPT ALL TABLE old_archive_rows) UNION ALL (TABLE old_archive_rows EXCEPT ALL TABLE actual)`, values);
    assert.equal(diff.rows.length, 0);
  }
  assert.deepEqual(await stamps(), initial);
});
