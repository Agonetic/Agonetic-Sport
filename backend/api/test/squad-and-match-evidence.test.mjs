// Exercise the read role through the real routes, with the match and squad keys
// supplied in the different forms in which a provider can leave them.
import { after, before, test } from "node:test";
import assert from "node:assert/strict";
import pg from "pg";
import { get, skip } from "./context.mjs";

let owner;
before(async () => {
  if (skip) return;
  owner = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await owner.connect();
});
after(() => owner?.end());

async function read(path) {
  const { response, body } = await get(path);
  assert.equal(response.status, 200, path);
  return body;
}

test("a merged nation's latest squad uses both match and appearance aliases, once per game", { skip }, async () => {
  // Edition 9401 has the newest fixture but no minutes there. Edition 9402 has
  // an alias as host, as visitor, and a fixture indexed under both team keys.
  await owner.query(`
    INSERT INTO core.teams(id,name,is_national,merged_into) VALUES
      (9401,'Senegal',true,NULL),(9402,'Egypt',true,NULL),(9403,'Morocco',true,NULL),(9404,'Sénégal',true,9401);
    INSERT INTO core.competitions(id,name,kind) VALUES
      (9401,'Coupe d’Afrique des nations 2025','international'),(9402,'Africa Cup of Nations','international');
    INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label)
      VALUES (9401,9401,2025,'2025'),(9402,9402,2025,'2025');
    INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date)
      VALUES (9401,9401,2025,'pitchapi','finished',9401,9402,1,0,'2026-01-08'),
             (9402,9402,2025,'pitchapi','finished',9404,9403,1,0,'2026-01-11'),
             (9403,9402,2025,'pitchapi','finished',9403,9404,1,0,'2026-01-14'),
             (9404,9402,2025,'pitchapi','finished',9404,9401,1,0,'2026-01-18'),
             (9405,9401,2025,'pitchapi','finished',9401,9403,1,0,'2026-01-21');
    INSERT INTO core.players(id,name) VALUES (9401,'Old squad'),(9402,'Current squad');
    INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id,minutes_played)
      VALUES (2025,9401,9401,9401,90),(2025,9402,9401,9402,70),(2025,9403,9404,9402,30),
             (2025,9404,9404,9402,80),(2025,9405,9401,9401,0);
  `);
  const { data } = await read("/api/nations/t_v0009401?season=2025/2026");
  assert.deepEqual(data.players.rows.map((p) => [p.name, p.matches, p.minutes]), [["Current squad", 3, 180]]);
});

for (const [minutes, z, visible] of [[10, 0.99999975, false], [10, -0.99999975, false], [10, 1, true], [10, -1, true], [20, 0.1, true]]) {
  test(`match grade eligibility before rounding at ${minutes} minutes, z=${z}`, { skip }, async () => {
    await owner.query("UPDATE core.player_match_stats SET minutes_played=$1 WHERE season_id=2025 AND match_id=1 AND player_id=104", [minutes]);
    await owner.query("UPDATE agg.player_match_grades SET minutes=$1, z=$2 WHERE season_id=2025 AND match_id=1 AND player_id=104", [minutes, z]);
    const player = "p_aaaab4";
    const performance = await read(`/api/read/performance?season=2025/2026&leagues=all&appearance=m_aaaaa1:${player}`);
    const ranking = await read("/api/rankings/match?match=m_aaaaa1");
    const entry = ranking.grades.find((g) => g.playerId === player);
    const displayed = [performance.data.row.grade != null, entry.grade != null, entry.rank != null];
    for (const suffix of ["/players", "/players/display"]) {
      const { data } = await read("/api/matches/m_aaaaa1" + suffix);
      const row = data.find((r) => r.player.id === player);
      displayed.push(Object.values(row.stats).some((group) => Object.values(group.stats)
        .some((s) => s.key === "vega_grade" && s.stat.value != null)));
    }
    assert.deepEqual(displayed, Array(5).fill(visible));
  });
}

test("the published index keeps visible ties, and NaN cannot qualify a short appearance", { skip }, async () => {
  await owner.query(`
    UPDATE core.player_match_stats SET minutes_played=10 WHERE season_id=2025 AND match_id=1 AND player_id=104;
    UPDATE agg.player_match_grades
    SET minutes=CASE WHEN player_id=104 THEN 10 ELSE 70 END,
        z=CASE player_id WHEN 101 THEN 1.1000001 WHEN 102 THEN 1.100001 ELSE 'NaN'::real END
    WHERE season_id=2025 AND match_id=1 AND player_id IN (101,102,104)
  `);
  const { grades } = await read("/api/rankings/match?match=m_aaaaa1");
  assert.deepEqual(grades.filter((r) => r.rank != null).map((r) => [r.playerId, r.rank]),
    [["p_aaaab1", 1], ["p_aaaab2", 1]]);
  const performance = async (id) =>
    (await read(`/api/read/performance?season=2025/2026&leagues=all&appearance=m_aaaaa1:${id}`)).data;
  const cameo = await performance("p_aaaab4"), leader = await performance("p_aaaab2");
  assert.deepEqual([cameo.row.grade, cameo.row.gradeZ, cameo.gradeStatus, cameo.rank, leader.rank],
    [null, null, "below_display_threshold", null, { rank: 1, total: 2 }]);
});

test("untimed first-half changes count toward results, never toward average time", { skip }, async () => {
  // Match 1: the host's change is untimed, the visitor's is at 45+7.
  // Match 5: the visitor's change is at 23 and the host's is untimed.
  await owner.query(`
    UPDATE core.match_events SET period='first_half', minute=CASE WHEN match_id=5 AND team_id=1 THEN 23 END
      WHERE season_id=2025 AND match_id IN (1,5) AND event_type='substitution';
    INSERT INTO core.match_events(season_id,match_id,team_id,seq,event_type,minute,period)
      VALUES (2025,1,2,13,'substitution',52,'first_half');
  `);
  const impact = async (id) => (await read(`/api/teams/t_aaaaa${id}/substitutions?season=2025/2026`)).data;
  const mixed = await impact(1), timed = await impact(2), unknown = await impact(4);
  assert.deepEqual([mixed.matches, mixed.pointsThen, mixed.points, mixed.minute, timed.minute, unknown.matches, unknown.minute],
    [2, 4, 4, 23, 45, 1, null]);
});
