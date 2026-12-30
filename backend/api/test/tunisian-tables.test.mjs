import { test } from "node:test";
import assert from "node:assert/strict";
import pg from "pg";
import { get, skip } from "./context.mjs";

// Tunisia, archive of l_v0000332 in chronological order. ! is a decision.
// Check the rows [club,W,D,L,GF,GA,points including bonuses] against the season sheets:
// https://www.kawarji.com/ligue-1/2021-2022 (and subsequent seasons),
// https://www.rsssf.org/tablest/tun2022.html through tun2024.html.
// Use the FTF tie-breaks (not overall GD), TAS 2022/A/8986 on CA-CSCH and
// the LNFP's 0-2 for ESM-CAB (May 2023) where the publications differ.
const clubs = {
  ASM: 18293, ASR: 16318, ASS: 13903, CA: 17245, CAB: 15572, CSCH: 16450,
  CSHL: 15248, CSS: 14090, EGSG: 18087, ESHS: 16829, ESM: 15567, ESS: 13370,
  EST: 1197, ESZ: 14260, OB: 14099, OSB: 15709, ST: 14965, USBG: 17627,
  USM: 13446, UST: 18988,
};

const seasons = {
  2021: {
    games: `
      CA1-1ASR ESZ0-2OB USM2-0CSCH UST2-1CAB CSCH0-0ESZ CSHL1-2UST CAB0-0ESHS OB1-0ASS ASR0-1USM EST1-0CSS ESS1-0CA ESM0-0USBG
      ESZ0-0ASR CSCH1-0OB ESHS2-1CSHL CAB1-2EST USM1-0ESS CA1-0ASS USBG0-1CSS UST1-1ESM CSS1-0UST USBG0-0EST ESM1-0ESHS CSHL0-1CAB
      CA1-0OB ESS1-1ESZ ASS0-0USM ASR1-0CSCH EST2-0CSHL CAB1-0ESM ESHS0-0CSS UST1-2USBG USM0-0CA OB1-2ASR CSCH2-0ESS ESZ0-0ASS
      CSS2-0ESM USBG1-2CSHL CSS1-2CAB USM2-1OB CA1-0ESZ ASS1-0CSCH USBG2-1ESHS ESM2-2CSHL ESS1-1ASR UST2-1EST ESZ0-1USM CSCH1-1CA
      CSHL1-2CSS CAB1-2USBG OB0-0ESS ASR2-2ASS EST3-0ESM ESHS3-1UST ESHS0-1EST ASS0-0ESS CAB0-1UST CSCH0-0USM OB0-1ESZ ASR0-1CA
      CSHL0-0USBG ESZ2-1CSCH ASS0-1OB UST1-0CSHL ESHS1-0CAB USM0-1ASR USBG1-0ESM ESS2-0ASS EST0-0ESHS ESM2-1CSS CA1-1ESS CSS1-0EST
      ASR1-0ESZ ESS0-0USM OB0-1CSCH ASS1-0CA ESM1-0UST CSS0-1USBG CSHL0-0ESHS EST4-0CAB ESHS1-1ESM CAB2-0CSHL USM1-0ASS CSCH0-1ASR
      OB1-0CA UST0-0CSS EST0-0USBG ESZ0-3ESS ESM2-1CAB USBG0-0UST CSS1-1ESHS CSHL2-1EST ESS1-0CSCH CA2-0USM ASS2-1ESZ ASR0-0OB
      EST3-0UST CSHL0-0ESM CAB2-0CSS ESHS1-1USBG OB0-0USM ASR0-2ESS CSCH0-0ASS ESZ0-1CA USM0-1ESZ ASS1-0ASR CA0-2CSCH! ESS2-2OB
      UST2-1ESHS CSS2-0CSHL USBG0-1CAB ESM1-2EST USM1-0CA USBG1-5ESS EST2-1CSS EST1-0USM ESS1-1CSS USBG0-1CA ESS2-4USM ESM2-1ESHS
      OB3-0ESZ CSS0-0USBG CA0-0EST USM0-0USBG CSS3-0CA ESZ1-1ESM ESHS1-0OB EST1-0ESS CAB2-1ASS UST5-3ASR USM1-0CSS CA0-1ESS
      OB2-0ESM ESHS1-1ESZ USBG0-3EST CA2-1USM ESS3-0USBG CSS1-1EST ESHS2-1ESM ESZ1-0OB CSS1-0ESS OB0-0ESHS ESM1-0ESZ CA2-1USBG
      USM3-2EST ESM0-0OB ESZ1-1ESHS USM2-0ESS USBG0-1CSS EST3-1CA USBG0-2USM CA0-0CSS ESS1-1EST ESS0-0CA CSS2-2USM EST2-1USBG
      ESZ3-1CSHL ESZ1-1ESM
    `,
    a: [
      ["EST",8,3,3,20,7,27], ["CSS",6,3,5,12,10,21], ["USBG",5,6,3,10,8,21], ["UST",6,3,5,13,15,21],
      ["CAB",6,1,7,13,15,19], ["ESM",4,5,5,11,15,17], ["ESHS",3,7,4,11,11,16], ["CSHL",2,4,8,9,18,10],
    ],
    b: [
      ["USM",6,5,3,8,5,23], ["ESS",5,7,2,14,8,22], ["CA",6,4,4,10,8,22], ["ASR",5,5,4,10,10,20],
      ["ASS",4,5,5,7,9,17], ["CSCH",4,4,6,8,9,16], ["OB",4,4,6,9,10,16], ["ESZ",3,4,7,6,13,13],
    ],
    title: [
      ["EST",6,3,1,16,8,24], ["USM",6,2,2,16,9,22], ["CSS",3,5,2,10,7,16], ["CA",3,3,4,6,10,15],
      ["ESS",3,3,4,13,11,13], ["USBG",0,2,8,3,19,3],
    ],
    relegation: [
      ["ESHS",2,3,1,6,5,9], ["OB",2,2,2,5,2,9], ["ESM",2,2,2,5,6,9], ["ESZ",1,3,2,4,7,6],
    ],
  },
  2022: {
    games: `
      USBG1-0OSB ASR0-0ASS CSCH3-0CAB ESS2-1UST ST2-0ESHS ESHS0-5ESS UST1-1CAB ASS1-0OB OSB1-0ASR OB0-0USM CAB2-2ESHS CSCH0-1UST
      ESM1-2USM ASR1-0USBG OB2-2OSB USBG2-0ESM EST2-1CSCH ESHS0-0UST ASS0-2USM ST1-1CSCH ASR0-0ESM USBG1-0OB ESS2-2ST CAB0-1EST
      CSCH0-1ESHS ESM0-0ASS OB1-0ASR EST3-0UST ESS3-0CSCH ST0-1CAB OB3-1ESM OSB2-2ASS ESHS0-0EST ASS1-0USBG UST1-1ST CAB1-2ESS
      ESM1-0OSB CSS0-0ESHS USBG1-0USM ASR1-1CA CA1-2OB USM1-0ASR CSCH2-0CSS EST1-1CSS ESM0-0CA CSS1-1ST USM3-0CA ST2-1EST
      ESS1-0CSS CA1-0ASS CSS1-0CAB OSB0-1CA USM1-0OSB UST1-1CSS EST2-0ESS CA0-1USBG UST0-2ESS CSS1-1EST ESHS2-1ST CAB2-0CSCH
      OSB0-1USBG USM0-1OB ASS1-0ASR CA2-0ESM ESS2-1ESHS CSCH0-2EST ST0-1CSS CAB1-1UST ESM2-1USBG CA1-3USM OB3-2ASS ASR0-1OSB
      OSB0-2OB USM1-0ESM ASS0-1CA USBG1-0ASR EST2-0ST UST1-0CSCH CSS0-1ESS ESHS0-1CAB OB1-1USBG CA3-0OSB USM2-0ASS ESM3-2ASR
      ESS1-2EST UST2-0ESHS CSCH1-0ST CAB0-0CSS OSB0-0USM USBG1-1CA ASS1-1ESM ASR1-4OB ST0-2ESS! ESHS2-0CSCH CSS0-1UST EST4-0CAB
      USM0-1USBG ESM1-0OB ASS1-0OSB CA1-0ASR UST2-2EST CSCH0-0ESS ESHS1-1CSS CAB1-2ST OSB3-4ESM OB2-3CA USBG2-2ASS ASR0-2USM
      ST2-1UST EST2-0ESHS CSS2-0CSCH ESS0-2CAB ESS1-0CSS CA1-0OB USBG1-2EST USM1-0UST CAB3-0OSB ASS0-3ST ESHS0-0ESM CSS0-0CA
      OB0-1USBG UST0-1ESS ST1-0CAB ESM0-0ASS OSB4-0ESHS OSB1-1ST CAB3-0ESM ESHS5-1ASS ASS0-1CAB ESHS1-2ST ESM2-1OSB EST1-1USM
      ESS2-1USM CA4-1UST USBG2-0CSS! OB2-0EST CSS0-0OB UST1-1USBG EST1-0ESS USM0-1CA ST1-1ESM OSB1-1ASS CAB2-2ESHS CA0-1ESS
      ESM1-2ESHS ST0-1ASS OSB0-1CAB OB2-0UST CSS1-0EST USBG3-2USM UST0-4CSS CA1-0EST ESS2-0USBG USM3-0OB ESHS0-2OSB ASS2-0ESM
      CAB0-0ST ASS1-0ESHS ESM0-2CAB! ST2-0OSB CSS0-0USM OB0-0ESS ST2-1ESHS OSB1-1ESM CAB0-1ASS USBG1-1CA EST3-0UST CSS1-1ESS
      ESM2-1ST ASS1-2OSB ESHS1-0CAB UST0-4USM OB0-2CA! EST2-0USBG ESS3-0UST CA2-0CSS USM3-2EST USBG2-0OB UST2-2CA USM0-1ESS
      EST2-0OB CSS1-0USBG ESS0-0EST CA1-1USM OB2-0CSS USBG5-0UST USM3-1USBG UST1-2OB EST1-0CSS ESS2-0CA OB1-3USM USBG0-0ESS
      CSS4-0UST EST0-0CA USM1-1CSS CA2-1USBG ESS5-0OB UST1-6EST
    `,
    a: [
      ["EST",9,4,1,25,8,31], ["ESS",9,2,3,23,11,29], ["UST",4,6,4,13,15,18], ["CSS",3,7,4,9,10,16],
      ["ST",4,4,6,14,17,16], ["CAB",4,4,6,12,17,16], ["ESHS",3,5,6,9,18,14], ["CSCH",3,2,9,8,17,11],
    ],
    b: [
      ["USM",9,2,3,17,5,29], ["USBG",8,3,3,14,8,27], ["OB",7,3,4,21,14,24], ["CA",7,3,4,16,13,24],
      ["ESM",5,4,5,14,17,19], ["ASS",4,5,5,11,14,17], ["OSB",2,3,9,9,19,9], ["ASR",1,3,10,5,17,6],
    ],
    title: [
      ["ESS",9,4,1,19,3,34], ["EST",7,3,4,20,10,28], ["CA",7,5,2,17,9,27], ["USM",6,4,4,23,14,26],
      ["USBG",5,3,6,18,16,21], ["CSS",4,5,5,12,10,18], ["OB",4,2,8,9,20,16], ["UST",0,2,12,6,42,4],
    ],
    relegation: [
      ["ST",5,3,2,13,7,22], ["CAB",5,2,3,12,5,19], ["ASS",4,2,4,8,12,16], ["ESM",2,4,4,7,13,14],
      ["OSB",3,3,4,12,12,12], ["ESHS",3,2,5,12,15,11],
    ],
  },
  2023: {
    games: `
      EST1-0ASM ASS1-2ST USBG0-1CA ESM1-0UST CSS2-0CAB OB2-1ESS CA0-0EGSG CAB0-2USM ASM0-1CSS UST1-1EST ESS1-0USBG ST3-0OB
      EST3-2ESM CSS3-0UST USM3-1ASM OB2-1ASS USBG2-1ST EGSG0-3ESS ASS0-1USBG ST2-2EGSG ESM1-0CSS ASM0-0CAB UST2-2USM ESS1-1CA
      USBG0-1OB EGSG1-0ASS CA1-1ST CAB1-0UST CSS0-1EST USM3-2ESM EST2-0USM ST0-1ESS ASS1-2CA OB1-0EGSG UST1-0ASM ESM1-1CAB
      EGSG1-1USBG USM1-0CSS ESS3-0ASS CA3-1OB ASM1-1ESM CAB0-0CSS ESS0-0OB ST1-0ASS CA2-0USBG UST0-0ESM OB0-1ST EGSG0-1CA
      USM1-0CAB CSS3-0ASM USBG0-0ESS CAB0-2EST ASM0-3USM ESS2-1EGSG UST0-1CSS ESM0-2EST ST2-1USBG ASS2-0OB CSS2-0ESM CAB3-1ASM
      EGSG1-3ST USBG2-1ASS USM3-0UST ASM0-1EST EST3-0UST CA0-1ESS OB1-1USBG ST2-1CA ASS0-2EGSG ESM0-3USM EST1-0CSS UST1-2CAB
      USM1-2EST CA1-0ASS CAB4-2ESM ESS0-0ST EGSG1-0OB ASM0-1UST ESM0-1ASM EST1-1CAB CSS0-0USM USBG5-0EGSG OB0-1CA ASS1-2ESS
      UST2-1ASM CAB2-0ESM EGSG0-0USBG ASS3-1OB ESM0-0UST USBG1-0ASS OB0-0CAB ASM1-0EGSG UST0-0OB CAB2-0USBG ASS2-0EGSG ESM3-1ASM
      EGSG1-0CAB OB2-1ESM USBG0-0UST ASM0-1ASS CAB2-0ASS UST1-0EGSG OB3-0ASM ESM3-1USBG EST2-0ST USM0-0ESS CSS0-0CA CA1-0USM
      CAB1-0ASM EGSG1-0ESM ASS1-3UST USBG0-1OB ESS0-1EST ST0-0CSS EST1-0CA CSS0-1USM ST1-1ESS CSS0-0ESS CA0-0ST UST1-0CAB
      ESM1-0ASS ASM2-1USBG USM1-1EST OB0-0EGSG ESM2-2CAB USBG1-0EGSG ST0-0USM ESS0-0CA OB3-0ASS ASM3-1UST EST1-1CSS ESS0-0USM
      UST0-0ESM ASS0-1USBG CAB1-0OB CA1-3CSS ST2-0EST EGSG1-0ASM USM4-0CA CSS0-0ST EGSG1-0ASS EST3-2ESS USBG1-1CAB OB3-0UST
      ASM1-0ESM UST2-1USBG ASS1-0ASM ESM2-1OB CAB2-2EGSG ESS0-0ST ASS1-0CAB USBG3-0ESM EGSG3-1UST ASM0-3OB USM1-0CSS UST0-2ASS
      ESM1-1EGSG ASM2-2CAB CA1-2EST OB2-1USBG ST1-1CA EGSG1-2OB CAB2-0UST ASS2-2ESM USBG1-2ASM EST2-0USM ESS1-2CSS CA0-0ESS
      USM1-1ST ASS1-0ASM CSS0-0EST
    `,
    a: [
      ["ESS",7,4,1,15,5,25], ["ST",7,3,2,18,10,24], ["CA",7,3,2,14,7,24], ["USBG",4,3,5,13,11,15],
      ["OB",4,2,6,8,14,14], ["EGSG",3,3,6,9,18,12], ["ASS",1,0,11,7,19,3],
    ],
    b: [
      ["EST",10,2,0,20,5,32], ["USM",8,2,2,22,9,26], ["CSS",6,2,4,12,4,20], ["CAB",4,4,4,12,13,16],
      ["ESM",2,3,7,10,20,9], ["UST",2,3,7,6,17,9], ["ASM",1,2,9,4,18,5],
    ],
    title: [
      ["EST",6,3,1,13,7,24], ["USM",3,5,2,8,5,16], ["CSS",2,6,2,6,5,13], ["ST",1,8,1,5,5,13],
      ["ESS",0,7,3,4,7,10], ["CA",1,5,4,4,11,9],
    ],
    relegation: [
      ["OB",8,3,3,21,9,30], ["CAB",6,5,3,17,10,27], ["EGSG",5,4,5,11,11,21], ["UST",5,4,5,11,16,21],
      ["ESM",4,5,5,15,17,20], ["USBG",4,3,7,12,15,19], ["ASS",6,1,7,13,15,19], ["ASM",5,1,8,13,20,16],
    ],
  },
};

const originalB = [
  ["CA",7,4,3,11,6,25], ["USM",6,5,3,8,5,23], ["ESS",5,7,2,14,8,22], ["ASR",5,5,4,10,10,20],
  ["ASS",4,5,5,7,9,17], ["OB",4,4,6,9,10,16], ["ESZ",3,4,7,6,13,13], ["CSCH",3,4,7,6,10,13],
];


function expected(rows, first) {
  return rows.map(([club, w, d, l, gf, ga, pts], index) =>
    [first + index, "t_v" + String(clubs[club]).padStart(7, "0"), club, w + d + l, w, d, l, gf, ga, gf - ga, pts]);
}

async function standings(year) {
  const { response, body } = await get(`/api/standings?competition=l_v0000332&season=${year}-${year + 1}`);
  assert.equal(response.status, 200);
  return body;
}

async function checkSeason(year, counted, downFrom, groupB = seasons[year].b) {
  const { a, title, relegation } = seasons[year];
  const body = await standings(year);
  assert.equal(body.format, "split");
  const regular = 2 * a.length * (a.length - 1);
  assert.deepEqual(body.tables.map((t) => [t.stage, t.name, t.matchesCounted, t.rows.map((r) =>
    [r.position, r.id, r.name, r.played, r.wins, r.draws, r.losses, r.goalsFor, r.goalsAgainst, r.difference, r.points])]), [
    ["playoffs", "Championship Round", counted, expected(title, 1)],
    ["playoffs", "Relegation Round", counted, expected(relegation, downFrom)],
    ["regular", "Group A", regular, expected(a, 1)],
    ["regular", "Group B", regular, expected(groupB, 1)],
  ]);
}

test("standings: Tunisia's groups, qualification bonuses, decisions and ties", { skip }, async (t) => {
  const db = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await db.connect();
  try {
    await db.query(`INSERT INTO core.countries(code) VALUES ('TUN') ON CONFLICT DO NOTHING;
      INSERT INTO core.seasons(id,label) SELECT y,y||'/'||(y+1) FROM generate_series(2021,2025) y ON CONFLICT DO NOTHING;
      INSERT INTO core.competitions(id,name,country_code,kind) VALUES (332,'Tunisian Ligue 1','TUN','league')`);
    await db.query("INSERT INTO core.teams(id,name) SELECT value::int,key FROM jsonb_each_text($1)", [clubs]);
    for (const year of [2021, 2022, 2023, 2024, 2025]) {
      const edition = 90000 + year;
      const { games, a, b } = seasons[year] ?? seasons[2022];
      await db.query(`INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label,is_current)
        VALUES ($1,332,$2,$3,false)`, [edition, year, `${year}-${year + 1}`]);
      // As in the archive, there is just one aggregate with every club.
      await db.query(`INSERT INTO agg.standings(competition_season_id,team_id,position,played,won,drawn,lost,goals_for,goals_against,points)
        SELECT $1,id,n,30,1,1,28,2,30,4 FROM unnest($2::int[]) WITH ORDINALITY AS team(id,n)`,
        [edition, [...a, ...b].map(([name]) => clubs[name])]);
      // Only the appealed fixture needs its precise date. Retain the chronological order of all other fixtures.
      const results = games.trim().split(/\s+/);
      const anchor = year === 2021 ? "2022-04-13" : `${year}-08-01`;
      const offset = year === 2021 ? results.indexOf("CA0-2CSCH!") : 0;
      const calendar = results.map((token, index) => {
        const [, h, gf, ga, v, decision] = /^([A-Z]+)(\d+)-(\d+)([A-Z]+)(!?)$/.exec(token);
        const id = year === 2021 && index === offset ? 797110 : year * 1000 + index;
        return { id, day: index - offset, home: clubs[h], away: clubs[v], gf, ga, status: decision ? "awarded" : "finished" };
      });
      // Even a calendar shaped like the old format must not split the later single league.
      await db.query(`INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date)
        SELECT id,$1,$2::smallint,'opta',status,home,away,gf,ga,$4::date + day
        FROM jsonb_to_recordset($3) AS game(id int,day int,home int,away int,gf int,ga int,status core.match_status)`,
        [edition, year, JSON.stringify(calendar), anchor]);
    }
    await db.query("SELECT ops.refresh_editions()");
    await t.test("2021/22: the TAS award changes group B but cannot redistribute the bonuses", () => checkSeason(2021, 154, 11));
    await t.test("2022/23: two relegations in the first phase and four awarded matches", () => checkSeason(2022, 198, 9));
    await t.test("2023/24: exclude the survival tie, count neither group twice", () => checkSeason(2023, 170, 7));
    await t.test("2021/22: a different award cannot reuse the TAS decision", async () => {
      await db.query("UPDATE core.matches SET away_score=3 WHERE id=797110 AND season_id=2021");
      assert.equal((await standings(2021)).tables[0].incomplete, true);
    });
    await t.test("2021/22: a different date cannot reuse the TAS decision", async () => {
      await db.query("UPDATE core.matches SET away_score=2,match_date='2022-04-12' WHERE id=797110 AND season_id=2021");
      assert.equal((await standings(2021)).tables[0].incomplete, true);
    });
    await t.test("2021/22: the same decision survives a provider changing the public fixture id", async () => {
      await db.query("UPDATE core.matches SET match_date='2022-04-13' WHERE id=797110 AND season_id=2021");
      await db.query("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES ('match','pitchapi','m_tncase',797110)");
      assert.equal((await db.query("SELECT api.public_id('match',797110) AS id")).rows[0].id, "m_tncase");
      await checkSeason(2021, 154, 11);
    });
    // Keep every public field and change only the affected public ids. The three
    // clubs identify group B and the two sides of the appealed fixture.
    const original = new Map();
    for (const year of [2021, 2022, 2023]) {
      const body = await standings(year);
      for (const table of body.tables) for (const row of table.rows)
        assert.deepEqual(Object.keys(row).sort(), ["difference", "draws", "goalsAgainst", "goalsFor", "id", "imageUrl", "losses", "name", "played", "points", "position", "uefaId", "wins"]);
      original.set(year, body);
    }
    const aliases = { USM: "t_mona01", CA: "t_afri01", CSCH: "t_cheb01" };
    for (const names of [["USM"], ["CA"], ["CSCH"], Object.keys(aliases)]) {
      await t.test(`public team id changes preserve the phases and the TAS decision: ${names.join(", ")}`, async () => {
        try {
          for (const name of names)
            await db.query("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES ('team','pitchapi',$1,$2)", [aliases[name], clubs[name]]);
          for (const [year, previous] of original) {
            const expected = structuredClone(previous);
            for (const table of expected.tables) for (const row of table.rows)
              if (names.includes(row.name)) row.id = aliases[row.name];
            const current = await standings(year);
            assert.equal(current.format, "split", String(year));
            assert.deepEqual(current, expected);
          }
        } finally {
          await db.query("DELETE FROM core.provider_ids WHERE entity_type='team' AND provider='pitchapi' AND provider_key=ANY($1)", [names.map((name) => aliases[name])]);
        }
      });
    }
    await t.test("2021/22: the on-field result and the original qualification places", async () => {
      await db.query("UPDATE core.matches SET status='finished',home_score=1,away_score=0 WHERE id=797110 AND season_id=2021");
      await checkSeason(2021, 154, 11, originalB);
    });
    await t.test("2024/25 onwards: preserve the single league", async () => {
      for (const year of [2024, 2025]) {
        const body = await standings(year);
        assert.equal(body.format, undefined);
        assert.deepEqual(body.tables.map((table) => [table.name, table.rows.length, table.incomplete]), [["Tunisian Ligue 1", 16, undefined]]);
      }
    });
    await t.test("a missing leg, a duplicate and a tie substituted for a league fixture stay incomplete", async () => {
      await db.query(`DELETE FROM core.matches WHERE season_id=2021 AND id=2021000;
        UPDATE core.matches SET home_team_id=other.home_id,away_team_id=other.away_id
          FROM (SELECT home_team_id AS home_id,away_team_id AS away_id FROM core.matches WHERE season_id=2022 AND id=2022113) other
          WHERE season_id=2022 AND id=2022112;
        DELETE FROM core.matches WHERE season_id=2023 AND home_team_id=13903 AND away_team_id=18293 AND id=2023146`);
      await db.query("SELECT ops.refresh_editions()");
      for (const year of [2021, 2022, 2023]) {
        const body = await standings(year);
        assert.equal(body.format, undefined);
        assert.equal(body.tables[0].incomplete, true, String(year));
      }
    });
  } finally {
    await db.end();
  }
});
