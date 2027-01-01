// The tables of the seasons played in groups. Failure modes, written first: docs/audits/2026-12-28/FAILURE_MODES_GROUP_TABLES.md (GT-n).
// The matches are the site's own, the tables those Wikipedia publishes, both read on 28 December 2026.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { GROUP_LEAGUES, groupTables } from "../src/group-tables.mjs";

const DATA = JSON.parse(readFileSync(new URL("./fixtures/group-leagues.json", import.meta.url)));
const TITLE = "Championship Round", EUROPE = "Europe Play-offs", DOWN = "Relegation Round";
const season = (key) => {
  const { clubs, matches, among } = DATA[key], side = (n, score) => ({ id: clubs[n][0], name: clubs[n][1], score });
  const [league, , label] = key.split("|");
  return { league, label, ids: among && new Set(among.map((n) => clubs[n][0])), matches: matches.map(([day, h, a, hs, as, status = "finished"], id) => ({ id: `m_${String(id).padStart(4, "0")}`, day, status, home: side(h, hs), away: side(a, as) })) };
};
const tables = (key, change = (x) => x) => { const s = season(key); return groupTables(s.league, s.label, change(s.matches), s.ids); };
const brief = (list) => list.map((t) => [t.stage ?? null, t.name, t.rows.length, t.rows[0].position]);
const lines = (t) => t.rows.map((r) => `${r.played} ${r.wins} ${r.draws} ${r.losses} ${r.goalsFor} ${r.goalsAgainst} ${r.points}`);
const same = (key, shape) => {
  const got = tables(key);
  assert.deepEqual(brief(got), shape, key);
  got.forEach((t, n) => DATA[key].published[n] && assert.deepEqual(lines(t), DATA[key].published[n], `${key}, ${t.name || "first phase"}`));
  return got;
};
const phases = (clubs, ...groups) => [...groups.map(([name, size], n) => ["playoffs", name, size, 1 + groups.slice(0, n).reduce((s, g) => s + g[1], 0)]), ["regular", "", clubs, 1]];

test("GT-1 GT-3 Scotland, Bulgaria, Serbia: two or three groups, every point kept, as published", () => {
  same("l_1LMdEO|Premiership|2024/2025", phases(12, [TITLE, 6], [DOWN, 6]));
  same("l_v0000270|Bulgarian First League|2025-2026", phases(16, [TITLE, 4], [EUROPE, 4], [DOWN, 8]));
  same("l_2xBPKk|Super Liga|2024/2025", phases(16, [TITLE, 8], [DOWN, 8]));
  // Israel publishes both post-split tables with the pre-split points retained.
  same("l_16Sq13|Ligat ha'Al|2023-2024", phases(14, [TITLE, 6], [DOWN, 8]));
});

test("GT-2 GT-3 Austria, Belgium, Romania, Greece: the points halved, and the table says it", () => {
  const halved = (list) => list.map((t) => t.halved === true);
  assert.deepEqual(halved(same("l_3zsMpo|Bundesliga|2022/2023", phases(12, [TITLE, 6], [DOWN, 6]))), [true, true, false]);
  assert.deepEqual(halved(same("l_0kSJLz|Liga I|2025/2026", phases(16, [TITLE, 6], [DOWN, 10]))), [true, true, false]);
  assert.deepEqual(halved(same("l_3xwVF2|Super League 1|2024/2025", phases(14, [TITLE, 4], [EUROPE, 4], [DOWN, 6]))), [false, true, false, false]);
});

test("GT-4 GT-6 GT-8 Belgium with sixteen clubs, then with eighteen", () => {
  // The published relegation group counts its six matches alone; here a group whose points are not halved counts the whole season.
  const belgium = "l_2L6d1F|First Division A|2023/2024", got = tables(belgium), published = DATA[belgium].published;
  assert.deepEqual(brief(got), phases(16, [TITLE, 6], [EUROPE, 6], [DOWN, 4]));
  for (const n of [0, 1, 3]) assert.deepEqual(lines(got[n]), published[n]);
  assert.deepEqual(got[2].rows.map((r) => [r.played, r.points]), published[2].map((line) => [36, Number(line.split(" ").at(-1))]));
  same("l_2L6d1F|First Division A|2021/2022", phases(18, [TITLE, 4], [EUROPE, 4]));
});

test("GT-4 GT-7 Czechia: no table for the four clubs that play ties, and the last group starts at 11", () => {
  same("l_0F4I4F|1. Liga|2024/2025", [["playoffs", TITLE, 6, 1], ["playoffs", DOWN, 6, 11], ["regular", "", 16, 1]]);
});

test("GT-8 Switzerland with ten clubs: one table", () => {
  same("l_4d6Bwl|Super League|2022/2023", [[null, "", 10, 1]]);
});

test("GT-9 Colombia: two tournaments, the last one first, without their finals", () => {
  const half = (stage) => [[stage, "Group A", 4, 1], [stage, "Group B", 4, 1], [stage, "Regular Season", 20, 1]];
  same("l_1xXulJ|Primera A|2025", [...half("clausura"), ...half("apertura")]);
  // Three clubs on eight points: the one that led the group by its first phase goes to the final.
  assert.equal(same("l_1xXulJ|Primera A|2024", [...half("clausura"), ...half("apertura")])[3].rows[0].name, "CA Bucaramanga");
});

test("GT-10 the Conference League 2021/22: eight groups, qualifiers and knockout ties left out", () => {
  const groups = same("l_2WZ2tt|Conference League|2021/2022", [..."ABCDEFGH"].map((letter) => [null, `Group ${letter}`, 4, 1]));
  const row = groups.flatMap((t) => t.rows.map((r) => [t.name, r])).find(([, r]) => r.name === "Feyenoord Rotterdam");
  assert.deepEqual([row[0], row[1].position, row[1].points], ["Group E", 1, 14]);
});

test("GT-10 GT-12 the Champions League 2023/24: Barcelona before Porto, level on points, by the matches between them", () => {
  const groups = same("l_0bfbkO|Champions League|2023/2024", [..."ABCDEFGH"].map((letter) => [null, `Group ${letter}`, 4, 1]));
  assert.deepEqual(groups[7].rows.slice(0, 2).map((r) => [r.name, r.points, r.difference]), [["FC Barcelona", 12, 6], ["FC Porto", 12, 7]]);
});

test("the full Group Stage label identifies the same six European rounds as a bare number", () => {
  for (const key of ["l_2WZ2tt|Conference League|2021/2022", "l_0bfbkO|Champions League|2023/2024"]) {
    const expected = tables(key);
    const { ids } = season(key);
    const rounds = (name) => (matches) => {
      let n = 0;
      return matches.map((game) => {
        if (!ids.has(game.home.id) || !ids.has(game.away.id)) return game;
        const round = ++n <= 96 ? name(Math.ceil(n / 16)) : "Round of 16";
        return { ...game, round };
      });
    };
    assert.equal(expected.length, 8);
    assert.deepEqual(tables(key, rounds(String)), expected);
    assert.deepEqual(tables(key, rounds((n) => "Group Stage - " + n)), expected);
    assert.deepEqual(tables(key, rounds((n) => "Group Stage " + n)), expected);
    assert.equal(tables(key, rounds(() => "Group Stage - 7")), null);
    assert.equal(tables(key, rounds(() => "Quarter-finals - 1")), null);
  }
});

test("GT-5 one match missing, in the first phase or in a group: nothing", () => {
  for (const key of ["l_1LMdEO|Premiership|2024/2025", "l_2L6d1F|First Division A|2023/2024", "l_1xXulJ|Primera A|2025"])
    for (const n of [3, DATA[key].matches.length - 6]) assert.equal(tables(key, (list) => list.filter((_, i) => i !== n)), null, `${key} without ${n}`);
  assert.equal(tables("l_2WZ2tt|Conference League|2021/2022", (list) => list.filter((m) => m.day !== "2021-09-30")), null);
});

test("GT-13 a season with a table and no finished match gives nothing, whatever the league", () => {
  const planned = [{ id: "m1", day: "2026-03-01", status: "scheduled", home: { id: "t1", name: "A", score: null }, away: { id: "t2", name: "B", score: null } }];
  for (const [key] of Object.entries(DATA)) {
    const [league, , season] = key.split("|");
    for (const matches of [[], planned]) assert.equal(groupTables(league, season, matches, new Set(["t1", "t2"])), null, key);
  }
});

test("GT-11 a season under way, a league without groups: nothing", () => {
  const unplayed = (m) => ({ ...m, status: "not_started", home: { ...m.home, score: null }, away: { ...m.away, score: null } });
  for (const day of ["2025-04-10", "2025-05-10"]) assert.equal(tables("l_1LMdEO|Premiership|2024/2025", (list) => list.map((m) => (m.day > day ? unplayed(m) : m))), null, day);
  const { matches } = season("l_1LMdEO|Premiership|2024/2025");
  assert.equal(groupTables("l_3FJFUl", "2024/2025", matches), null);
  assert.equal(GROUP_LEAGUES.l_3FJFUl, undefined);
});

test("distinct fixtures across contributing phases, including regular games between clubs without a group", () => {
  for (const [key, expected, regular] of [
    ["l_2L6d1F|First Division A|2023/2024", 312, 240],
    ["l_0F4I4F|1. Liga|2024/2025", 270, 240],
    ["l_1LMdEO|Premiership|2024/2025", 228, 198],
  ]) {
    const result = tables(key);
    assert.deepEqual(result.map((t) => t.matchesCounted), result.map((t) => t.stage === "regular" ? regular : expected));
  }
});

test("a missing group match must never be replaced by a later elimination game", () => {
  const psg = "l_0bfbkO|Champions League|2023/2024";
  const { matches, ids } = season(psg);
  const phase = matches.filter((m) => ids.has(m.home.id) && ids.has(m.away.id)).slice(0, 96);
  for (const m of phase) {
    assert.ok(!tables(psg, (games) => games.filter((g) => g.id !== m.id)), m.id + " " + m.day);
  }
  assert.deepEqual(tables(psg, (games) => games.slice(0, -1)), tables(psg));
});

test("a closed group needs both legs, and a tournament must actually have its played final", () => {
  const key = "l_3zsMpo|Bundesliga|2022/2023";
  for (const when of ["2023-04-30", "2023-05-07", "2023-05-14", "2023-05-21"]) {
    assert.ok(!tables(key, (games) => games.map((g) => g.day <= when ? g : { ...g, status: "not_started" })), when);
    assert.ok(!tables(key, (games) => games.filter((g) => g.day <= when)), when);
  }
  const colombia = "l_1xXulJ|Primera A|2025";
  for (const n of [1, 2]) assert.ok(!tables(colombia, (games) => games.slice(0, -n)));
  assert.ok(!tables(colombia, (games) => games.map((m, n) => n === games.length - 1 ? { ...m, away: m.home } : m)));
});
