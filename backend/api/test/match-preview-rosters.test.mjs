// The public preview may use a club's newer roster only if both identities are reliable.
import { after, before, test } from "node:test";
import assert from "node:assert/strict";
import pg from "pg";
import { get, skip } from "./context.mjs";
import { quarantinePlayerLink } from "./transfermarkt-fixture.mjs";

let db;
const path = "/api/matches/m_aaaaa6/preview";

before(async () => {
  if (skip) return;
  db = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await db.connect();
  // Match 6 is club 2 at home. Player 104 last appeared there in match 4, before the squad read.
  await db.query(`
    INSERT INTO agg.player_season_stats(season_id,competition_season_id,team_id,player_id,appearances,starts,minutes)
      SELECT season_id,competition_season_id,home_team_id,104,2,2,160 FROM core.matches WHERE id=6
      ON CONFLICT DO NOTHING;
    INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current) VALUES
      ('team','transfermarkt','584',2,true), ('team','transfermarkt','884',2,false),
      ('player','transfermarkt','9104',104,true), ('player','transfermarkt','8104',104,false);
    INSERT INTO core.provider_squads(provider,club_key,season_year,player_key,read_on)
      SELECT 'transfermarkt','584',season_id,'9199',match_date FROM core.matches WHERE id=5;`);
});
after(() => db?.end());

async function preview() {
  const { response, body } = await get(path);
  assert.equal(response.status, 200);
  const player = body.data.players["home:p_aaaab4"];
  assert.ok(player);
  return [player.departed, player.probableRole];
}

const gone = [true, "departed"];
const eligible = [false, null];
for (const [type, current, retired, owner, other] of [["player", "9104", "8104", 104, 101], ["team", "584", "884", 2, 1]]) {
  for (const [kind, key, entity] of [["retired key of this owner", retired, owner], ["current key under another owner", current, other]]) {
    for (const ledger of ["Reep", "provider"]) {
      test(`preview ignores a disputed ${type} (${ledger}, ${kind}) until resolved`, { skip }, async () => {
        const before = await preview();
        if (ledger === "Reep") {
          await db.query(`INSERT INTO ops.reep_links(entity_type,target_provider,target_key,entity_id,reep_id,release_stamp,
            release_sha256,direction,anchor_tier,anchor_provider,anchor_key,status)
            VALUES ($1,'transfermarkt',$2,$3,'r','v1',repeat('a',64),'forward','tier0a','opta','anchor','quarantined')`,
            [type, key, entity]);
        } else {
          await db.query(`INSERT INTO ops.provider_links(entity_type,provider,provider_key,entity_id,rule,quarantined_at,quarantine_reason)
            VALUES ($1,'transfermarkt',$2,$3,'snapshot',now(),'manual')`, [type, key, entity]);
        }
        const disputed = await preview();
        if (ledger === "Reep") {
          await db.query(`UPDATE ops.reep_links SET status='superseded'
            WHERE entity_type=$1 AND target_provider='transfermarkt' AND target_key=$2`, [type, key]);
        } else {
          await db.query(`UPDATE ops.provider_links SET quarantined_at=NULL,quarantine_reason=NULL
            WHERE entity_type=$1 AND provider='transfermarkt' AND provider_key=$2`, [type, key]);
        }
        assert.deepEqual([before, disputed, await preview()], [gone, eligible, gone]);
      });
    }
  }
}

test("a stale roster or current membership cannot prove departure, a later club appearance still can", { skip }, async () => {
  await db.query("UPDATE core.provider_squads SET read_on=(SELECT match_date FROM core.matches WHERE id=1) WHERE club_key='584'");
  assert.deepEqual(await preview(), eligible);
  await db.query(`INSERT INTO core.provider_squads(provider,club_key,season_year,player_key,read_on)
    SELECT 'transfermarkt','584',season_id,'9104',match_date FROM core.matches WHERE id=5`);
  assert.deepEqual(await preview(), eligible);
  await quarantinePlayerLink(db, 104, "7104");
  await db.query(`INSERT INTO core.lineup_players(season_id,match_id,team_id,player_id,is_starter)
      SELECT season_id,id,away_team_id,104,true FROM core.matches WHERE id=5`);
  assert.deepEqual(await preview(), gone);
});

test("the preview remains read-only and bounds its identity lookups to the two squads", { skip }, async (t) => {
  const { rows } = await db.query(`
    SELECT has_function_privilege('vega_read',p.oid,'EXECUTE') AS callable,
      has_table_privilege('vega_read','core.absence_squad_links','SELECT') AS exposed,
      EXISTS (SELECT FROM aclexplode(p.proacl) WHERE grantee=0 AND privilege_type='EXECUTE') AS public
    FROM pg_proc p WHERE oid='api.match_preview_bundle(integer)'::regprocedure`);
  assert.deepEqual(rows, [{ callable: true, exposed: false, public: false }]);
  await db.query(`
    INSERT INTO core.players(id,name) SELECT n,'Reserve '||n FROM generate_series(20001,30000) n;
    INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
      SELECT 'player','transfermarkt',n::text,n FROM generate_series(20001,30000) n;
    INSERT INTO agg.player_season_stats(season_id,competition_season_id,team_id,player_id,appearances,starts,minutes)
      SELECT season_id,competition_season_id,CASE WHEN n<=20025 THEN home_team_id ELSE away_team_id END,n,1,1,90
      FROM core.matches, generate_series(20001,20050) n WHERE id=6;
    INSERT INTO ops.provider_links(entity_type,provider,provider_key,entity_id,rule,quarantined_at,quarantine_reason)
      SELECT 'player','transfermarkt',n::text,n-1,'snapshot',now(),'manual' FROM generate_series(20010,30000,25) n;
    INSERT INTO ops.reep_links(entity_type,target_provider,target_key,entity_id,reep_id,release_stamp,
                              release_sha256,direction,anchor_tier,anchor_provider,anchor_key,status)
      SELECT 'player','transfermarkt',n::text,n-1,'r'||n,'s',repeat('0',64),'forward','tier0a','opta','k'||n,'quarantined'
      FROM generate_series(20020,30000,25) n;
    ANALYZE core.provider_ids; ANALYZE ops.provider_links; ANALYZE ops.reep_links; ANALYZE agg.player_season_stats;`);
  const marks = async () => (await db.query("SELECT season_id, xmin::text, updated_at FROM core.matches WHERE id=6")).rows;
  const before = await marks();
  const first = await get(path);
  assert.equal(first.response.status, 200);
  assert.ok(Object.keys(first.body.data.players).length >= 51);
  assert.deepEqual((await get(path)).body, first.body);
  assert.deepEqual(await marks(), before);

  // The function's internal scans are opaque in EXPLAIN. Count actual reads in its transaction.
  await db.query("BEGIN READ ONLY; SET LOCAL ROLE vega_read; SET LOCAL work_mem='4MB'");
  try {
    const plan = await db.query("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) SELECT api.match_preview_bundle(api.internal_id('match', $1))", ["m_aaaaa6"]);
    const temp = plan.rows[0]["QUERY PLAN"][0].Plan["Temp Written Blocks"];
    assert.equal(temp, 0);
    await db.query("RESET ROLE");
    const { rows: scans } = await db.query(`SELECT relname, seq_tup_read + coalesce(idx_tup_fetch,0) AS visits
      FROM pg_stat_xact_user_tables WHERE (seq_scan>0 OR idx_scan>0) AND
      (relname IN ('provider_ids','provider_links','reep_links') OR relname LIKE 'lineup_players_s%') ORDER BY relname`);
    const links = scans.filter(r => !r.relname.startsWith("lineup_players_s"));
    assert.deepEqual(scans.filter(r => !links.includes(r)).map(r => r.relname), ["lineup_players_s" + before[0].season_id]);
    assert.deepEqual(links.map(r => r.relname), ["provider_ids", "provider_links", "reep_links"]);
    const visits = links.reduce((total, row) => total + Number(row.visits), 0);
    t.diagnostic(JSON.stringify({ scans, temp }));
    assert.ok(visits < 10000, `preview visited ${visits} identity rows for two squads`);
  } finally {
    await db.query("ROLLBACK");
  }
});
