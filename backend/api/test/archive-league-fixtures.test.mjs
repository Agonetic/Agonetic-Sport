// A regular edition publishes a reviewed archive game under the existing
// match id. Unreviewed matches stay in the archive and a later native game wins.
import { before, test } from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { get, skip, context } from "./context.mjs";

function seed(script) {
  const cmd = `import sys
sys.path[:0] = [sys.argv[1]]
from vega.store import connect_local
db = connect_local(sys.argv[2])
x = db.execute
with db.transaction():
${script}`;
  const result = spawnSync("python3", ["-c", cmd, fileURLToPath(new URL("../..", import.meta.url)),
    process.env.VEGA_V2_API_NODE_TEST_DSN], { encoding: "utf8" });
  assert.equal(result.status, 0, result.stderr);
}

before(() => {
  if (skip) return;
  seed(`
    x("INSERT INTO core.competitions(id,name,kind) VALUES (9101,'Earlier','league'),(9102,'Current','league')")
    x("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES ('competition','pitchapi','l_shared',9102)")
    x("""INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label,is_current,archive_key,archive_name)
         VALUES (9101,9101,2025,'2025/2026',false,'g:shared','Earlier'), (9102,9102,2025,'2025-2026',false,NULL,NULL)""")
    x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,match_date,home_team_id,away_team_id,
                                  home_score,away_score,archive_key)
         VALUES (94101,9101,2025,'vega','finished','2025-08-03',3,2,2,1,'g:shared:1'),
                (94102,9101,2025,'vega','finished','2025-08-07',2,1,1,0,'g:shared:2'),
                (94103,9102,2025,'vega','finished','2025-08-15',2,1,0,1,NULL)""")
    if x("SELECT to_regclass('core.league_match_links')").fetchone()[0]:
        x("""INSERT INTO core.league_match_links(match_id,season_id,competition_season_id,archive_season_id,home_team_id,
                      away_team_id,source_home,source_away,match_date,home_score,away_score,status)
             VALUES(94101,2025,9102,9101,1,2,3,2,'2025-08-03',2,1,'finished')""")
    x("INSERT INTO core.match_events(season_id, match_id, seq, event_type, minute, period, team_id) VALUES (2025,94101,1,'goal',21,'first_half',3)")
    x("INSERT INTO core.match_coverage(season_id,match_id,events) VALUES (2025,94101,'ok')")
    x("SELECT ops.refresh_editions()")`);
});

const season = "/api/fixtures/season?league=l_shared&season=2025%2F2026";
const item = "/api/matches/m_v0094101/summary";
const page = "/api/fixtures?league=l_shared&season=2025-2026&status=all";

test("calendar, navigation, pages and match detail keep the archive match id", { skip }, async () => {
  for (const path of [season, season + "&detail=nav", page]) {
    const { response, body } = await get(path);
    assert.equal(response.status, 200);
    assert.deepEqual(body.data.matches.map(row => row.id).sort(), ["m_v0094101", "m_v0094103"]);
  }
  const game = await get(item);
  assert.equal(game.response.status, 200);
  assert.equal(game.body.data.match.league, "Current");
  assert.equal((await get("/api/matches/m_v0094102/summary")).response.status, 404);
  const [e] = await context.reader.read("SELECT match_count::int,finished_count::int FROM api.editions WHERE competition_season_id=9102", []);
  assert.deepEqual(e, { match_count: 2, finished_count: 2 });
  const a = await context.reader.read("SELECT match_id FROM api.archive_matches WHERE season_id=2025 AND competition_id='g:shared' ORDER BY match_id", []);
  assert.deepEqual(a.map(r => r.match_id), [94101, 94102]);
});

test("the archive goal belongs to the displayed club even with an older spelling", { skip }, async () => {
  const events = await get("/api/matches/m_v0094101/events");
  assert.equal(events.response.status, 200);
  assert.deepEqual(events.body.data.events.map(e => e.team_id), ["t_aaaaa1"]);
  const [detail] = await context.reader.read(
    "SELECT home_internal_id,home_team_id,home_raw_team_id FROM api.match_detail_fixtures WHERE match_id=94101", []);
  assert.deepEqual(detail, { home_internal_id: 3, home_team_id: "t_aaaaa1", home_raw_team_id: "t_aaaaa3" });
});

test("a confirmed result can show its entire named goal list without inventing full coverage", { skip }, async () => {
  const match = "/api/matches/m_v0094101";
  const events = match + "/events";
  const isolated = await get("/api/matches/m_v0094102/events");
  assert.equal(isolated.response.status, 404);
  try {
    seed(`
    x("DELETE FROM core.match_coverage WHERE season_id=2025 AND match_id=94101")
    x("""UPDATE core.match_events SET seq=0,player_name='Earlier name',player_id=NULL,source_minute='21',
         score_home=1,score_away=0,period=NULL WHERE season_id=2025 AND match_id=94101""")
    x("""INSERT INTO core.match_events(season_id,match_id,seq,event_type,minute,team_id,source_minute,
          player_name,score_home,score_away) VALUES (2025,94101,1,'goal',54,2,'54','Visitor',1,1),
          (2025,94101,2,'goal',88,3,'88','Earlier name',2,1)""")`);
    const publicGame = await get(events);
    assert.equal(publicGame.response.status, 200);
    const expected = publicGame.body.data;
    assert.deepEqual(expected.events.map(e => [e.team_id, e.minute, e.player]), [
      ["t_aaaaa1", 21, { name: "Earlier name" }], ["t_aaaaa2", 54, { name: "Visitor" }],
      ["t_aaaaa1", 88, { name: "Earlier name" }],
    ]);
    const summary = (await get(item)).body.data;
    assert.equal(summary.state, "ready");
    assert.equal(summary.match.coverage.notice, "partial");
    assert.equal(summary.match.coverage.events, false, "goals alone do not prove zero cards");
    assert.equal((await get(match + "/lineups")).response.status, 404);
    const batch = await get("/api/matches/events?ids=m_v0094101,m_v0094102");
    assert.equal(batch.response.status, 200);
    assert.equal(batch.body.data.m_v0094102.error.code, "RESOURCE_NOT_FOUND");
    assert.deepEqual(batch.body.data.m_v0094101.data, expected);
    const page = (await get(match + "/page")).body.data.parts;
    assert.equal(page[item].body.data.match.coverage.notice, "partial");
    assert.deepEqual(page[events].body.data, expected);
    const getClub = async () => {
      const result = await get("/api/read/club?season=2025/2026&leagues=all&team=t_aaaaa1&include=shots");
      assert.equal(result.response.status, 200);
      return result.body.data.matches.find(m => m.id === "m_v0094101");
    };
    const clubMatch = await getClub();
    assert.ok(clubMatch);
    assert.deepEqual(clubMatch.goals.map(g => g.teamId), ["t_aaaaa1","t_aaaaa2","t_aaaaa1"]);
    for (const [field, wrong, value] of [
      ["score_disagreement", "true", "NULL"], ["score_away", "2", "1"],
      ["team_id", "3", "2"], ["minute", "NULL", "54"], ["player_name", "NULL", "'Visitor'"],
    ]) {
      seed(`    x("UPDATE core.match_events SET ${field}=${wrong} WHERE season_id=2025 AND match_id=94101 AND seq=1")`);
      assert.equal((await get(events)).response.status, 404, field);
      assert.equal((await get(item)).body.data.state, "pending", field);
      seed(`    x("UPDATE core.match_events SET ${field}=${value} WHERE season_id=2025 AND match_id=94101 AND seq=1")`);
    }
    seed("    x(\"INSERT INTO core.match_coverage(season_id,match_id,events) VALUES (2025,94101,'unavailable')\")");
    assert.equal((await get(events)).response.status, 404);
  } finally {
    seed(`
    x("DELETE FROM core.match_events WHERE season_id=2025 AND match_id=94101")
    x("INSERT INTO core.match_events(season_id, match_id, seq, event_type, minute, period, team_id) VALUES (2025,94101,1,'goal',21,'first_half',3)")
    x("""INSERT INTO core.match_coverage(season_id,match_id,events) VALUES (2025,94101,'ok')
         ON CONFLICT (season_id,match_id) DO UPDATE SET events='ok'""")`);
  }
});

test("summary and scorer changes invalidate the old validators at the same match revision", { skip }, async () => {
  const events = "/api/matches/m_v0094101/events";
  const previous = await get(item);
  const old = await get(events);
  try {
    seed(`    x("DELETE FROM core.match_coverage WHERE season_id=2025 AND match_id=94101")
    x("UPDATE core.match_events SET minute=22 WHERE season_id=2025 AND match_id=94101")`);
    const changed = await get(item, { "if-none-match": previous.response.headers.get("etag") });
    seed("    x(\"INSERT INTO core.match_coverage(season_id,match_id,events) VALUES (2025,94101,'ok')\")");
    const updated = await get(events, { "if-none-match": old.response.headers.get("etag") });
    assert.equal(updated.response.status, 200);
    assert.equal(changed.response.status, 200);
    assert.equal(changed.body.data.state, "pending");
    assert.equal(updated.body.data.events[0].minute, 22);
    assert.equal((await get(events, { "if-none-match": updated.response.headers.get("etag") })).response.status, 304);
  } finally {
    seed(`    x("UPDATE core.match_events SET minute=21 WHERE season_id=2025 AND match_id=94101")
    x("INSERT INTO core.match_coverage(season_id,match_id,events) VALUES (2025,94101,'ok') ON CONFLICT DO NOTHING")`);
  }
});

test("dates under review and penalty scores suspend a result", { skip }, async () => {
  for (const [field, value, restore] of [["date_unverified", "true", "false"], ["home_penalty_score", "1", "NULL"], ["away_penalty_score", "2", "NULL"]]) {
    seed(`    x("UPDATE core.matches SET ${field}=${value} WHERE id=94101")`);
    const status = (await get(item)).response.status;
    seed(`    x("UPDATE core.matches SET ${field}=${restore} WHERE id=94101")`);
    assert.equal(status, 404, field);
  }
});

test("a score correction suspends the link and a new native game cannot appear twice", { skip }, async () => {
  seed("    x('UPDATE core.matches SET away_score=0 WHERE id=94101')");
  assert.equal((await get(item)).response.status, 404);
  seed(`
    x("UPDATE core.matches SET away_score=1 WHERE id=94101")
    x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,match_date,home_team_id,away_team_id,home_score,away_score)
         VALUES (94104,9102,2025,'vega','finished','2025-08-03',2,1,1,2)""")`);
  assert.deepEqual((await get(season)).body.data.matches.map(r => r.id).sort(), ["m_v0094103", "m_v0094104"]);
  assert.equal((await get(item)).response.status, 404);
});

test("a reviewed league result shows the score-only notice without settling pending collection", { skip }, async () => {
  const match = "/api/matches/m_v0094103";
  const path = match + "/summary";
  const notice = async () => (await get(path)).body.data.match.coverage.notice;
  seed(`
    x("INSERT INTO core.match_coverage(season_id, match_id) VALUES (2025,94103)")`);
  const ordinary = await get(path);
  assert.equal(ordinary.body.data.match.coverage.notice, undefined, "pending is not absent");
  seed(`
    x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
         VALUES ('match','vega','league-sheet:https://example.org/report/1',94103)""")`);
  const reviewed = await get(path);
  assert.equal(reviewed.body.data.match.coverage.notice, "result");
  assert.equal(reviewed.body.data.state, "pending", "do not close the door on later statistics");
  assert.equal((await get(path, { "if-none-match": ordinary.response.headers.get("etag") })).response.status, 200);
  assert.equal((await get(path, { "if-none-match": reviewed.response.headers.get("etag") })).response.status, 304);
  const parts = (await get(match + "/page")).body.data.parts;
  assert.equal(parts[path].body.data.match.coverage.notice, "result");
  assert.deepEqual(parts[path].body.data.match.shots, []);
  assert.equal(reviewed.body.data.match.halfTime, undefined);
  seed("    x('UPDATE core.matches SET home_score_ht=0, away_score_ht=1, revision=revision+1 WHERE id=94103')");
  const interval = await get(path, { "if-none-match": reviewed.response.headers.get("etag") });
  assert.equal(interval.response.status, 200);
  assert.deepEqual(interval.body.data.match.halfTime, [0,1]);
  assert.equal(interval.body.data.match.coverage.notice, "result");
  assert.deepEqual((await get(match + "/page")).body.data.parts[path].body.data.match.halfTime, [0,1]);
  seed("    x('UPDATE core.matches SET home_score_ht=0, away_score_ht=0, revision=revision+1 WHERE id=94103')");
  assert.deepEqual((await get(path)).body.data.match.halfTime, [0,0]);
  seed("    x('UPDATE core.matches SET home_score_ht=NULL, away_score_ht=NULL, revision=revision+1 WHERE id=94103')");

  seed(`
    x("UPDATE core.match_coverage SET events='error' WHERE season_id=2025 AND match_id=94103")`);
  assert.equal(await notice(), undefined, "a collection error never proves absence");
  seed(`
    x("UPDATE core.match_coverage SET events='pending' WHERE season_id=2025 AND match_id=94103")
    x("INSERT INTO core.match_events(season_id, match_id, seq, event_type, minute, team_id) VALUES (2025,94103,1,'goal',54,1)")`);
  assert.notEqual(await notice(), "result", "a goal arrived before coverage caught up");
  seed(`
    x("UPDATE core.match_coverage SET events='ok' WHERE season_id=2025 AND match_id=94103")`);
  assert.equal(await notice(), "partial");
  const scorers = async () => (await get(match + "/events")).body.data.events[0].player;
  seed(`
    x("""UPDATE core.match_events SET score_home=0,score_away=1,period='second_half',player_name='Reviewed name'
           WHERE season_id=2025 AND match_id=94103""")`);
  assert.equal(await scorers(), undefined, "unverified free text stays private");
  seed(`
    x("INSERT INTO ops.family_provenance(match_id,family,provider) VALUES (94103,'events','vega')")`);
  assert.equal((await get(path)).body.data.match.coverage.events, false, "no claim about cards and substitutions");
  assert.deepEqual(await scorers(), { name: "Reviewed name" });
  const page = (await get(match + "/page")).body.data.parts;
  assert.equal(page[path].body.data.match.coverage.notice, "partial");
  assert.deepEqual(page[match + "/events"].body.data.events[0].player, { name: "Reviewed name" });
  seed(`
    x("UPDATE core.match_events SET score_away=0 WHERE season_id=2025 AND match_id=94103")`);
  const eventsStatus = async () => (await get(match + "/events")).response.status;
  assert.equal(await eventsStatus(), 404, "suspend a disputed score");
  seed(`
    x("UPDATE core.match_events SET score_away=1,period='first_half' WHERE season_id=2025 AND match_id=94103")`);
  assert.equal(await eventsStatus(), 404, "suspend a disputed period");
  seed(`
    x("UPDATE core.match_events SET period='second_half' WHERE season_id=2025 AND match_id=94103")
    x("UPDATE core.matches SET away_score_ht=1 WHERE season_id=2025 AND id=94103")`);
  assert.equal(await eventsStatus(), 404, "suspend a disputed half-time score");
  seed(`
    x("UPDATE core.matches SET source='opta',away_score_ht=NULL WHERE season_id=2025 AND id=94103")`);
  assert.equal(await eventsStatus(), 404, "a fixture takeover suspends the list");
  const [detail] = await context.reader.read(
    "SELECT events_ok FROM api.match_detail_state WHERE season_id=2025 AND match_id=94103", []);
  assert.equal(detail.events_ok, false, "only an event takeover can complete coverage");
  seed(`
    x("UPDATE core.matches SET source='vega' WHERE season_id=2025 AND id=94103")
    x("DELETE FROM ops.family_provenance WHERE family='events' AND match_id=94103")`);
  seed(`
    x("DELETE FROM core.match_events WHERE season_id=2025 AND match_id=94103")
    x("DELETE FROM core.match_coverage WHERE season_id=2025 AND match_id=94103")`);
  assert.equal(await notice(), "result", "an existing empty booking can have no coverage row");
  seed(`
    x("UPDATE core.matches SET source='opta' WHERE season_id=2025 AND id=94103")`);
  assert.equal(await notice(), undefined, "a native takeover wins even when the report remains linked");
  seed(`
    x("UPDATE core.matches SET source='vega' WHERE season_id=2025 AND id=94103")
    x("UPDATE core.provider_ids SET is_current=false WHERE entity_type='match' AND entity_id=94103 AND provider='vega'")`);
  assert.equal(await notice(), undefined);
});

test("looking for a score sheet stays on one match of one season", { skip }, async () => {
  seed(`
    x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,match_date,home_team_id,away_team_id,home_score,away_score)
         VALUES (94105,9102,2025,'vega','finished','2025-08-21',1,2,1,1)""")
    x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
         VALUES ('match','vega','league-sheet:https://example.org/report/2',94105)""")`);
  const [row] = await context.reader.read(
    "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) SELECT * FROM api.league_sheet_scores WHERE season_id=$1::smallint AND match_id=$2 LIMIT 1",
    [2025,94105],
  );
  const inspect = n => {
    assert.equal(n["Temp Written Blocks"], 0);
    const name = n["Relation Name"];
    if (name && n["Actual Loops"]) {
      if (/_\d{4}$/.test(name)) assert.ok(name.endsWith("_2025"), name);
      assert.ok(n["Actual Rows"] * n["Actual Loops"] <= 4, name);
    }
    n.Plans?.forEach(inspect);
  };
  assert.equal(row["QUERY PLAN"][0].Plan["Actual Rows"], 1);
  inspect(row["QUERY PLAN"][0].Plan);
});
