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
