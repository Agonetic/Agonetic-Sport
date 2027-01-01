/**
 * Red before code: docs/audits/2026-12-23/FAILURE_MODES_DIRECTORY_FULL_NAMES.md, whose items name the tests.
 * A player stored as "F. Last" and searched by his full name, in every kind of directory request; then what the lookup reads.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { after, before, test } from "node:test";
import pg from "pg";
import { context, skip } from "./context.mjs";
import { createReader } from "../src/db.mjs";
import { createHandler } from "../src/handler.mjs";

const S = encodeURIComponent("2025/2026");
// Synthetic people. `known`: [name, kind, source] of core.entity_names; `link`: Transfermarkt's name; `doubt`: the link is quarantined.
const PEOPLE = {
  jude: { name: "J. Berrin", link: "Jude Berrin" },
  jobe: { name: "J. Berrin", link: "Jobe Berrin" },
  unknownBerrin: { name: "J. Berrin", known: [["J. Berrin", "source_spelling", "pitchapi"]] },
  erling: { name: "E. Håland", known: [["Erling Braut Håland", "source_spelling", "opta"]] },
  saka: { name: "B. Sakar" },
  rodri: { name: "R. Hernán", known: [["Rodri", "source_spelling", "pitchapi"]] },
  lucas: { name: "Lucas Herrán" },
  lucasShort: { name: "L. Herrán", link: "Lucas Herrán" },
  luis: { name: "L. Herrán", known: [["Luis Herrán", "source_spelling", "pitchapi"]] },
  unknownHerran: { name: "L. Herrán" },
  vermeil: { name: "S. Vermeil" },
  doubted: { name: "D. Ricer", link: "Dylan Ricer", doubt: true },
  merged: { name: "B. Sakar", merged: true },
  virgil: { name: "V. van Dorn", known: [["Virgil van Dorn", "source_spelling", "pitchapi"]] },
  jean: { name: "J. Matel", link: "Jean-Philippe Matel" },
  benjamin: { name: "B. Whitel", link: "Benjamin Whitel" },
  joe: { name: "Joe Felin" },
  joel: { name: "J. Felin", link: "Joel Felin" },
  ngolo: { name: "N. Kantor", known: [["N’Golo Kantor", "source_spelling", "opta"]] },
};
let owner, reader;
const id = {}, key = {};
before(async () => {
  if (skip) return;
  owner = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await owner.connect();
  for (const statement of readFileSync(new URL("./read-10x.sql", import.meta.url), "utf8").split(/;\s*\n/).filter((s) => s.trim()))
    await owner.query(statement);
  // Players who play at home and away, in the same season: the people take their places.
  const places = (await owner.query(`SELECT a.player_id id,k.public_id FROM api.player_appearances a JOIN api.player_keys k USING(player_id)
    WHERE a.season_id=2025 AND a.player_id BETWEEN 30002 AND 32900 AND a.minutes>0 AND a.status='finished'
    GROUP BY 1,2 HAVING count(DISTINCT a.team_id=a.home_team_id)=2 ORDER BY 1 LIMIT ${Object.keys(PEOPLE).length}`)).rows;
  for (const [i, [who, person]] of Object.entries(PEOPLE).entries()) {
    [id[who], key[who]] = [places[i].id, places[i].public_id];
    await owner.query("UPDATE core.players SET name=$2 WHERE id=$1", [id[who], person.name]);
    for (const [name, kind, source] of person.known ?? [])
      await owner.query("INSERT INTO core.entity_names(entity_type,entity_id,name,normalized,kind,source) VALUES ('player',$1,$2,lower($2),$3,$4)", [id[who], name, kind, source]);
    if (person.link) {
      const provider = String(900000 + i);
      await owner.query("INSERT INTO core.provider_players(provider,provider_key,name,read_on) VALUES ('transfermarkt',$1,$2,'2025-09-01')", [provider, person.link]);
      await owner.query("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES ('player','transfermarkt',$1,$2)", [provider, id[who]]);
      if (person.doubt)
        await owner.query("INSERT INTO ops.provider_links(entity_type,provider,provider_key,entity_id,rule,quarantined_at,quarantine_reason) VALUES ('player','transfermarkt',$1,$2,'unknown',now(),'birth_date_differs')", [provider, id[who]]);
    }
    if (person.merged) await owner.query("UPDATE core.players SET merged_into=$2 WHERE id=$1", [id[who], id.jude]);
  }
  await owner.query("UPDATE core.teams SET name='Stade Vermeil' WHERE id=31040");
  // Everyone else has a spelling and a Transfermarkt page too: reading them all must cost more than reading a few.
  const others = "FROM core.players p WHERE p.id BETWEEN 30001 AND 33000 AND p.id<>ALL($1::int[])";
  await owner.query(`INSERT INTO core.entity_names(entity_type,entity_id,name,normalized,kind,source) SELECT 'player',p.id,'Prénom '||p.name,lower('Prénom '||p.name),'source_spelling','pitchapi' ${others}`, [Object.values(id)]);
  await owner.query(`INSERT INTO core.provider_players(provider,provider_key,name,read_on) SELECT 'transfermarkt',(800000+p.id)::text,'Prénom '||p.name,'2025-09-01' ${others}`, [Object.values(id)]);
  await owner.query(`INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) SELECT 'player','transfermarkt',(800000+p.id)::text,p.id ${others}`, [Object.values(id)]);
  await owner.query("ANALYZE core.players; ANALYZE core.entity_names; ANALYZE core.provider_players; ANALYZE core.provider_ids; ANALYZE core.teams");
  reader = createReader(process.env.VEGA_V2_API_NODE_TEST_DSN, { role: "vega_read", max: 4 });
});
after(() => Promise.all([owner?.end(), reader?.end()]));

async function ask(text, more = "minutes=0") {
  const statements = [];
  const read = (sql, values, options) => (statements.push({ sql, values }), reader.read(sql, values, options));
  const q = text === null ? "" : `&q=${encodeURIComponent(text)}`;
  const response = await createHandler({ read, clock: () => context.now, versions: { strict: true } })(new Request(`https://api.test/api/read/players?depth=full&season=${S}&limit=100&${more}${q}`));
  const body = await response.json();
  assert.equal(response.status, 200, `${text} ${more} ${JSON.stringify(body).slice(0, 300)}`);
  return { players: body.data.players, total: body.pagination.total, statements };
}
const who = (players) => players.map((p) => Object.keys(key).find((k) => key[k] === p.id) ?? p.id).sort();
const lookups = (answer) => answer.statements.filter((s) => s.sql.includes("vega:v2:players:named"));

const FOUND = {
  "A1, A2: the fuller name that holds the text, not the one that says otherwise": [["jude berrin", ["jude"]], ["jobe berrin", ["jobe"]]],
  "A3: more words are known than were typed": [["erling haland", ["erling"]]],
  "A4: nothing fuller is known": [["bukayo sakar", ["saka"]], ["rodrigo hernan", ["rodri"]], ["josh berrin", ["unknownBerrin"]]],
  "A5: no guess when someone has the name": [["lucas herran", ["lucas", "lucasShort"]], ["luis herran", ["luis"]]],
  "A11: the start of a first name, when nobody has it whole": [["ben whitel", ["benjamin"]], ["joe felin", ["joe"]], ["joel felin", ["joel"]]],
  "A7: the start of a surname": [["jude ber", ["jude"]], ["bukayo sak", []], ["jobe be", ["jobe"]], ["jo b", []]],
  "A8: a doubted link says nothing": [["declan ricer", ["doubted"]], ["dylan ricer", ["doubted"]]],
  "A10: case, accents, signs, spaces": [["JUDE  Bérrin", ["jude"]], ["virgil van dorn", ["virgil"]], ["jean-philippe matel", ["jean"]], ["n’golo kantor", ["ngolo"]],
    ["jude\u00a0berrin", ["jude"]], ["jude\u202fberrin", ["jude"]], ["jude %", []], ["jude _errin", []], ["jude berrin\\", []]],
};
for (const [name, cases] of Object.entries(FOUND))
  test(name, { skip }, async () => {
    for (const [text, wanted] of cases) for (const more of ["minutes=0", "minutes=0&venue=home"]) {
      const { players, total } = await ask(text, more);
      assert.deepEqual(who(players), [...wanted].sort(), `${text}, ${more}`);
      assert.equal(total, wanted.length, `${text}, ${more}`);
    }
  });

test("A disputed alias cannot reject a plausible search until both owners are clear", { skip }, async () => {
  const player = id.benjamin;
  const link = String(900000 + Object.keys(PEOPLE).indexOf("benjamin"));
  try {
    assert.deepEqual(who((await ask("bruno whitel")).players), []);
    for (const [providerKey, ownerId] of [["retired", player], [link, id.jean]]) {
      await owner.query(`INSERT INTO ops.reep_links(entity_type,target_provider,target_key,entity_id,reep_id,release_stamp,
          release_sha256,direction,anchor_tier,anchor_provider,anchor_key,status)
        VALUES ('player','transfermarkt',$1,$2,'prior','release',repeat('0',64),'forward','tier0a','opta','o','quarantined')`,
        [providerKey, ownerId]);
      assert.deepEqual(who((await ask("bruno whitel")).players), ["benjamin"]);
      await owner.query("UPDATE ops.reep_links SET status='superseded' WHERE target_provider='transfermarkt' AND target_key=$1", [providerKey]);
      assert.deepEqual(who((await ask("bruno whitel")).players), []);
    }
  } finally {
    await owner.query("DELETE FROM ops.reep_links WHERE target_provider='transfermarkt' AND target_key IN ($1,'retired')", [link]);
  }
});

test("A saved search and the directory follow changed aliases between publications", { skip }, async () => {
  const handler = createHandler({ read: reader.read, clock: () => context.now, versions: { strict: true } });
  const query = `season=${S}&q=bruno%20whitel`;
  const directory = `/api/read/players?depth=full&limit=100&minutes=0&${query}`;
  const generation = (await owner.query("SELECT generation::text AS n FROM api.publication")).rows[0].n;
  for (const path of [`/api/search?${query}`, directory, `${directory}&generation=${generation}`]) {
    const fetch = async (tag) => handler(new Request(`https://api.test${path}`, {
      headers: tag ? { "if-none-match": tag } : {},
    }));
    const expectPlayers = async (res, wanted) => {
      assert.equal(res.status, 200, path);
      const body = await res.json();
      assert.deepEqual(who((body.data ?? body).players), wanted, path);
      const tag = res.headers.get("etag");
      assert.ok(tag);
      assert.equal((await fetch(tag)).status, 304, path);
      return tag;
    };
    const before = await expectPlayers(await fetch(), []);
    let held;
    try {
      await owner.query(`INSERT INTO ops.reep_links(entity_type,target_provider,target_key,entity_id,reep_id,release_stamp,
          release_sha256,direction,anchor_tier,anchor_provider,anchor_key,status)
        VALUES ('player','transfermarkt','old-alias',$1,'prior','release',repeat('0',64),'forward','tier0a','opta','o','quarantined')`,
        [id.benjamin]);
      held = await expectPlayers(await fetch(before), ["benjamin"]);
    } finally {
      await owner.query("DELETE FROM ops.reep_links WHERE target_provider='transfermarkt' AND target_key='old-alias'");
    }
    assert.equal(await expectPlayers(await fetch(held), []), before);
  }
});

test("A stale page is rejected before resolving player aliases", { skip }, async () => {
  const statements = [];
  const read = (sql, values, options) => (statements.push(sql), reader.read(sql, values, options));
  const handler = createHandler({ read, clock: () => context.now, versions: { strict: true } });
  const query = `https://api.test/api/read/players?depth=full&season=${S}&minutes=0&q=bruno%20whitel`;
  const stale = (await owner.query("SELECT (generation+1)::text AS n FROM api.publication")).rows[0].n;
  for (const pin of ["v=0000000000000000", `generation=${stale}`]) {
    for (const method of ["HEAD", "GET"]) {
      statements.length = 0;
      const res = await handler(new Request(`${query}&${pin}`, { method, headers: { "if-none-match": '"previous-page"' } }));
      assert.equal(res.status, 409);
      assert.ok(!statements.some((sql) => sql.includes("vega:v2:players:named")), `${method} ${pin}`);
    }
  }
});

test("A6: a club's name is the club's", { skip }, async () => {
  const { players } = await ask("stade vermeil");
  assert.ok(players.length > 0);
  assert.ok(players.every((p) => p.team.includes("Stade Vermeil")), JSON.stringify(players.map((p) => p.team)));
  assert.deepEqual(who((await ask("simon vermeil")).players), ["vermeil"]);
});

test("B1, B2: with every other condition, the player as the same request gives him without a search", { skip }, async () => {
  const { rows: [match] } = await owner.query(`SELECT k.provider_key id FROM core.player_match_stats s JOIN core.provider_ids k ON k.entity_type='match' AND k.entity_id=s.match_id AND k.provider='pitchapi'
    WHERE s.season_id=2025 AND s.player_id=$1 AND s.minutes_played>0 LIMIT 1`, [id.jude]);
  // docs/audits/2026-12-25/FAILURE_MODES_ENTITY_READS.md, N2: the clubs each of them plays at home for.
  const clubs = (await owner.query(`SELECT DISTINCT api.public_id('team',a.team_id) id FROM api.player_appearances a
    WHERE a.season_id=2025 AND a.minutes>0 AND a.team_id=a.home_team_id AND a.player_id=ANY($1::int[]) ORDER BY 1`, [[id.jude, id.saka]])).rows.map((row) => row.id).join();
  let found = 0;
  for (const more of [`teams=${clubs}&minutes=0`, `venue=home&teams=${clubs}`, `from=2025-07-01&to=2025-12-31&teams=${clubs}&minutes=0`, `leagues=l_wideAA,l_wideBB&venue=home&teams=${clubs}`, "minutes=0", "venue=home", "venue=away&minutes=0", "from=2025-07-01&to=2025-08-10", "result=win&minutes=0", "role=starter&minutes=0", "league=l_wideAA&minutes=0", "leagues=l_wideAA,l_wideBB",
    "league=l_wideBB&venue=home&minutes=0", `match=${match.id}`, "group=D&minutes=0", "venue=home&group=O&minutes=0", "stats=goals:0", "sort=goals&basis=total", "venue=home&sort=goals&basis=total",
    "sort=name&direction=asc", "ranking=score", "venue=home&sort=score"]) {
    // Whole pages of the selection until both are met, or to its end; then the search in it.
    const everyone = [], met = (person) => everyone.some((p) => p.id === key[person]);
    for (let page = 1, total = 1; everyone.length < total && !(met("jude") && met("saka")); page += 1) {
      const answer = await ask(null, `${more}&whole=1&page=${page}`);
      total = answer.total;
      if (!answer.players.length) break;
      everyone.push(...answer.players);
    }
    for (const person of ["jude", "saka"]) {
      const text = person === "jude" ? "jude berrin" : "bukayo sakar", wanted = everyone.filter((p) => p.id === key[person]);
      // Exercise both pagination paths for each condition. Keep both names on
      // both paths in the unfiltered and home selections.
      const pages = more === "minutes=0" || more === "venue=home" ? ["", "&whole=1"] : [person === "jude" ? "" : "&whole=1"];
      for (const whole of pages) {
        const answer = await ask(text, more + whole);
        assert.deepEqual(answer.players, wanted, `${text}, ${more}${whole}`);
        assert.equal(answer.total, wanted.length, `${text}, ${more}${whole}`);
      }
      found += wanted.length;
    }
  }
  assert.ok(found >= 36, `${found} found: the conditions must keep the players most of the time`);
  assert.deepEqual((await ask("jude berrin", "minutes=0&detail=profile")).players.map((p) => p.id), [key.jude]);
  assert.equal((await ask("jude berrin", "from=2025-12-01&minutes=0")).total, 0, "no match among those kept");
});

test("B3, C1: any other text: the same statement and the same answer, and one word asks nothing more", { skip }, async () => {
  // Nobody is added to the statement: it is the one of before, and so is its answer (compared with main in preuves/directory-full-names/).
  const texts = ["berrin", "j. berrin", "jude", "ju", "égal 7", "egal 7 club large 31005", "stade vermeil", "club large", "ligue large b", "lucas herrán club", "zzzz zzzz", "j b", "·", "%"];
  const counts = new Map([["berrin", 3], ["j. berrin", 3], ["jude", 0]]);
  for (const text of texts) for (const more of ["minutes=0", "venue=home&minutes=0"]) {
    const answer = await ask(text, more), main = answer.statements.at(-1);
    if (more === "minutes=0" && counts.has(text)) assert.equal(answer.total, counts.get(text), text);
    assert.ok(!main.sql.includes("d.internal_id=ANY($"), `${text}, ${more}: nobody added`);
    assert.ok(!/ /.test(text) ? lookups(answer).length === 0 : lookups(answer).length <= 1, `${text}: ${lookups(answer).length} lookups`);
  }
});

test("C2, C3: the lookup reads the names from the index, the fuller names of those players alone, and writes nothing to disk", { skip }, async () => {
  for (const text of ["jude berrin", "bukayo sakar", "zzzz zzzz"]) {
    const [{ sql, values }] = lookups(await ask(text));
    await owner.query("BEGIN; SET LOCAL ROLE vega_read; SET LOCAL jit=off; SET LOCAL work_mem='512kB'");
    let root;
    try { root = (await owner.query("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, values)).rows[0]["QUERY PLAN"][0].Plan; } finally { await owner.query("ROLLBACK"); }
    const walk = (n) => [n, ...(n.Plans || []).flatMap(walk)], nodes = walk(root).filter((n) => n["Actual Loops"]);
    // The seed has 3,000 players and few clubs: only the clubs may be read whole.
    for (const table of ["players", "entity_names", "provider_players", "provider_ids", "player_list_editions"]) {
      const rows = nodes.filter((n) => n["Relation Name"] === table).reduce((sum, n) => sum + (n["Actual Rows"] + (n["Rows Removed by Filter"] ?? 0)) * n["Actual Loops"], 0);
      assert.ok(rows <= 20, `${text}: ${rows} rows of ${table}`);
    }
    assert.equal((root["Temp Read Blocks"] ?? 0) + (root["Temp Written Blocks"] ?? 0), 0);
  }
});
