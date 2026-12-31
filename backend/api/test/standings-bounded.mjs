// The former first statement of standingsBody (reference.mjs before 31 December 2026), as the reference of standings-bounded.test.mjs: it
// builds the table of every season of the league, then keeps one.
export const FORMER_STANDINGS = `WITH edition AS (
       SELECT k.competition_season_id FROM api.edition_keys k
       CROSS JOIN LATERAL (
         SELECT r.season,r.native_label,r.is_current FROM api.standing_rows r
         WHERE r.competition_season_id=k.competition_season_id
         UNION ALL
         SELECT x.season,x.native_label,x.is_current FROM api.standings_withheld(k.competition_season_id) x
         LIMIT 1) s
       WHERE k.league_id=$1 AND ($2::text IS NULL OR k.season=$2 OR k.native_label=$2)
       ORDER BY coalesce(s.is_current,false) DESC,s.season DESC LIMIT 1)
     SELECT r.* FROM api.standing_rows r WHERE r.competition_season_id=(SELECT competition_season_id FROM edition)
     ORDER BY CASE r.stage WHEN 'playoffs' THEN 0 WHEN 'clausura' THEN 1 WHEN 'regular' THEN 2 WHEN 'apertura' THEN 3 ELSE 4 END,
       r.stage NULLS FIRST,
       CASE WHEN r.stage = 'playoffs' THEN
         CASE
           WHEN r.group_name ~* '(?:title|championship|champions)' THEN 0
           WHEN r.group_name ~* '(?:europe|conference|uefa|qualification)' THEN 1
           WHEN r.group_name ~* '(?:relegation|play-?out)' THEN 2
           ELSE 3
         END
       ELSE 0 END,
       r.group_name NULLS FIRST,r.position,r.name`;

const CLUBS = 4;
/** An edition of `league` in `year` in the state asked for: `kind` how the base keeps it (only the first is in api.editions), `current` what it is
 * said to be, `table` the tables it has. Its four clubs have met once. */
export async function addEdition(db, { league, id, year, kind = "listed", current = null, table = "none", label = String(year), status = "finished" }) {
  await db.query("INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label,is_current,cup_key,archive_key) VALUES ($1,$2,$3,$4,$5,$6,$7)",
    [id, league, year, label, current, kind === "cup" ? `open-cups:drawn-${league}:${year}` : null, kind === "archive" ? `drawn-${league}-${year}` : null]);
  if (kind !== "without a match")
    await db.query(`INSERT INTO core.matches(competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date)
      SELECT $1::int,$2::int,'opta',$3::core.match_status,400000+h,400000+a,CASE WHEN $3='finished' THEN 1 END,CASE WHEN $3='finished' THEN 0 END,make_date($2::int,9,1)
      FROM generate_series(1,${CLUBS}) h,generate_series(1,${CLUBS}) a WHERE h<a`, [id, year, status]);
  if (["vega", "both", "official behind", "contradictory and vega"].includes(table))
    await db.query(`INSERT INTO agg.standings(competition_season_id,team_id,position,played,won,drawn,lost,goals_for,goals_against,points,updated_at)
      SELECT $1::int,400000+t,t,3,4-t,0,t-1,4-t,t-1,3*(4-t),'2026-12-01' FROM generate_series(1,${CLUBS}) t`, [id]);
  if (["official", "both", "official behind", "contradictory", "contradictory and vega"].includes(table)) {
    const behind = table === "official behind" ? 1 : 0;
    await db.query(`INSERT INTO core.standings_official(competition_season_id,team_id,position,played,won,drawn,lost,goals_for,goals_against,points,source,as_of,basis)
      SELECT $1::int,400000+t,CASE WHEN $2 THEN 1 ELSE t END,3-$3::int,4-t,0,t-1,4-t,t-1,3*(4-t),'sportscore','2026-12-01',ARRAY[3-$3::int,4-t,0,t-1,4-t,t-1]::smallint[]
      FROM generate_series(1,${CLUBS}) t`, [id, table.startsWith("contradictory"), behind]);
  }
  if (table === "phases")
    await db.query(`INSERT INTO core.standings_official(competition_season_id,stage,group_name,team_id,position,played,won,drawn,lost,goals_for,goals_against,points,source,as_of)
      SELECT $1::int,p.stage,p.name,400000+t,t-p.first+1,3,1,1,1,3,3,20-t,'sportscore','2026-12-01'
      FROM (VALUES ('regular',NULL,1,4),('playoffs','Relegation round',3,4),('playoffs','Championship round',1,2)) p(stage,name,first,last),generate_series(p.first,p.last) t`, [id]);
}

const KINDS = ["listed", "listed", "listed", "cup", "archive", "without a match"];
const FLAGS = [true, false, false, null];
const TABLES = ["none", "none", "vega", "official", "both", "official behind", "contradictory", "contradictory and vega", "phases"];

/** 80 leagues of one to four seasons, drawn from every combination (always the same draw), written in the base. */
export async function drawnLeagues(db) {
  let state = 20261231; // mulberry32
  const draw = (list) => {
    state = (state + 0x6d2b79f5) | 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return list[((t ^ (t >>> 14)) >>> 0) % list.length];
  };
  const leagues = [];
  await db.query("BEGIN");
  for (let i = 0; i < 80; i++) {
    const league = 6000 + i, editions = [];
    await db.query("INSERT INTO core.competitions(id,name,kind) VALUES ($1,$2,$3)", [league, `Drawn league ${i}`, ["league", "cup", null][i % 3]]);
    for (let s = 0; s < 1 + (i % 4); s++) {
      // A season may have no name of its own.
      const edition = { league, id: 600000 + i * 10 + s, year: 2026 - s, kind: draw(KINDS), current: draw(FLAGS), table: draw(TABLES), label: draw([null, String(2026 - s)]) };
      await addEdition(db, edition);
      editions.push(edition);
    }
    leagues.push({ id: `l_v000${league}`, editions });
  }
  await db.query("COMMIT");
  await db.query("SELECT ops.refresh_editions()");
  await db.query("ANALYZE");
  return leagues;
}
