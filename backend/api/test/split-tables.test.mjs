// The tables of the leagues that split, worked out from their matches. Failure modes, written first:
// docs/audits/2026-12-24/FAILURE_MODES_LEAGUES_WITHOUT_TABLE.md, D (the numbers in the names).
// The matches are the provider's, read on 24 December 2026; the expected tables were published by others:
// Malta 2025/26 and Cyprus 2025/26 by RSSSF (rsssf.org/tablesm/malt2026.html, tablesc/cyp2026.html), the others by SportScore.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { SPLIT_LEAGUES, splitTables } from "../src/split-tables.mjs";

const DATA = JSON.parse(readFileSync(new URL("./fixtures/split-leagues.json", import.meta.url)));
const CYPRUS = "l_v0000286", MALTA = "l_v0000310", NEW_ZEALAND = "l_v0000314";
const season = (name) =>
  DATA[name].matches.map(([day, h, a, hs, as, status], n) => ({
    id: n, day, status, home: { id: `t_${h}`, name: DATA[name].clubs[h], score: hs }, away: { id: `t_${a}`, name: DATA[name].clubs[a], score: as },
  }));
const unplayed = (m) => ({ ...m, status: "not_started", home: { ...m.home, score: null }, away: { ...m.away, score: null } });
const TODAY = "2026-12-24";
const brief = (tables) => tables.map((t) => [t.stage ?? null, t.name, t.rows.map((r) => `${r.position} ${r.played} ${r.wins}-${r.draws}-${r.losses} ${r.goalsFor}:${r.goalsAgainst} ${r.points}`)]);

// The provider never gave twelve results of May 2026: the closing round is checked before its groups.
test("D1 Malta 2025/26: the opening round and its groups, and the closing round before its own, as published", () => {
  const closing = season("malta-2025-26").map((m) => (m.day > "2026-04-05" ? unplayed(m) : m));
  assert.deepEqual(brief(splitTables(MALTA, closing, "2026-04-06")), [
    ["clausura", "", ["1 11 7-4-0 20:7 25", "2 11 6-4-1 16:4 22", "3 11 5-4-2 12:12 19", "4 11 5-3-3 20:18 18", "5 11 4-5-2 16:7 17", "6 11 5-2-4 14:12 17",
      "7 11 4-4-3 10:11 16", "8 11 3-4-4 12:12 13", "9 11 3-2-6 11:17 11", "10 11 2-4-5 13:15 10", "11 11 1-3-7 9:21 6", "12 11 1-1-9 7:24 4"]],
    ["apertura", "Championship Round", ["1 16 10-4-2 26:10 34", "2 16 10-3-3 23:15 33", "3 16 8-5-3 20:11 29", "4 16 7-5-4 21:19 26", "5 16 7-4-5 20:16 25", "6 16 4-4-8 15:22 16"]],
    ["apertura", "Relegation Round", ["7 16 6-5-5 29:25 23", "8 16 6-4-6 21:26 22", "9 16 3-7-6 20:22 16", "10 16 4-4-8 20:26 16", "11 16 4-3-9 18:25 15", "12 16 1-4-11 13:29 7"]],
  ]);
  assert.equal(splitTables(MALTA, season("malta-2025-26"), "2026-12-24"), null, "twelve results are missing: no table for that season");
});

// Before 2024/25 Malta had no opening nor closing round. RSSSF: tablesm/malt2022.html, malt2023.html, malt2024.html; clubs level on points in any order.
const lines = (rows) => rows.map((r) => `${r.played} ${r.wins}-${r.draws}-${r.losses} ${r.goalsFor}:${r.goalsAgainst} ${r.points}`).sort();

test("D8 Malta 2021/22: twenty-two matches, then two groups of six, as published", () => {
  const tables = splitTables(MALTA, season("malta-2021-22"), TODAY);
  assert.deepEqual(tables.map((t) => [t.stage, t.name, t.rows.length, t.rows[0].name]), [
    ["playoffs", "Championship Round", 6, "Paola Hibernians FC"], ["playoffs", "Relegation Round", 6, "Valletta FC"], ["regular", "", 12, "Paola Hibernians FC"]]);
  assert.deepEqual(lines(tables[0].rows), ["27 15-9-3 46:23 54", "27 14-9-4 38:21 51", "27 13-6-8 33:24 45", "27 12-7-8 46:38 43", "27 10-11-6 35:27 41", "27 10-2-15 29:35 32"].sort());
  assert.deepEqual(tables[1].rows.map((r) => [r.position, r.played, r.points]), [[7, 27, 36], [8, 27, 34], [9, 27, 32], [10, 27, 30], [11, 27, 27], [12, 27, 18]]);
  assert.deepEqual(tables[2].rows.map((r) => r.points), [47, 45, 36, 35, 33, 29, 27, 26, 25, 23, 22, 12]);
});

test("D8 Malta 2022/23: one table of twenty-six matches, without the match that settled fourth place", () => {
  const [table, ...others] = splitTables(MALTA, season("malta-2022-23"), TODAY);
  assert.equal(others.length, 0);
  assert.deepEqual(lines(table.rows), ["26 22-3-1 45:10 69", "26 14-8-4 50:20 50", "26 14-6-6 46:19 48", "26 14-4-8 45:37 46", "26 14-4-8 37:32 46", "26 14-4-8 47:33 46", "26 10-7-9 30:26 37",
    "26 9-10-7 37:23 37", "26 8-9-9 25:32 33", "26 8-5-13 28:39 29", "26 5-10-11 28:38 25", "26 4-3-19 20:49 15", "26 4-2-20 21:58 14", "26 3-3-20 22:65 12"].sort());
});

test("D8 Malta 2023/24: one table of twenty-six matches, as published", () => {
  const [table, ...others] = splitTables(MALTA, season("malta-2023-24"), TODAY);
  assert.equal(others.length, 0);
  assert.deepEqual(table.rows.slice(0, 3).map((r) => [r.name, r.points]), [["Hamrun Spartans FC", 62], ["Floriana FC", 57], ["Sliema Wanderers FC", 50]]);
  assert.deepEqual(lines(table.rows), ["26 19-5-2 61:16 62", "26 18-3-5 53:19 57", "26 14-8-4 34:12 50", "26 12-7-7 40:23 43", "26 9-9-8 28:27 36", "26 9-8-9 29:28 35", "26 9-8-9 32:35 35",
    "26 8-10-8 26:28 34", "26 9-6-11 38:33 33", "26 7-10-9 19:32 31", "26 8-6-12 25:41 30", "26 6-9-11 26:31 27", "26 3-7-16 17:50 16", "26 0-6-20 14:67 6"].sort());
});

test("D2 the first day of the groups, not yet whole: the opening round stays", () => {
  const matches = season("malta-2026-27"), days = [...new Set(matches.map((m) => m.day))].sort();
  const split = days.find((day) => splitTables(MALTA, matches.filter((m) => m.day <= day), day)?.length === 2);
  const [table, ...others] = splitTables(MALTA, matches.filter((m) => m.day <= days[days.indexOf(split) - 1]), split);
  assert.deepEqual([others.length, table.stage, table.rows.length, table.rows[0].played], [0, "apertura", 12, 11]);
});

test("D2 Malta 2026/27 on 24 December: the opening round alone, its groups drawn", () => {
  const tables = splitTables(MALTA, season("malta-2026-27"), TODAY);
  assert.deepEqual(tables.map((t) => [t.stage, t.name, t.rows.length, t.rows[0].name, t.rows[0].points]), [["apertura", "Championship Round", 6, "Valletta FC", 32], ["apertura", "Relegation Round", 6, "Zabbar Saint Patrick FC", 27]]);
});

test("D2 before the split, one table; the leader of each phase as SportScore had it after eleven matches", () => {
  const cut = season("malta-2026-27").map((m) => (m.day > "2026-11-02" ? unplayed(m) : m));
  const [table, ...others] = splitTables(MALTA, cut, "2026-11-03");
  assert.equal(others.length, 0);
  assert.deepEqual(brief([table])[0][2].slice(0, 3), ["1 11 8-1-2 23:9 25", "2 11 6-2-3 21:14 20", "3 11 5-3-3 15:14 18"]);
});

test("D3 Cyprus 2025/26: the first six, the others, and the regular season", () => {
  const tables = splitTables(CYPRUS, season("cyprus-2025-26"), TODAY);
  assert.deepEqual(tables.map((t) => [t.stage, t.name, t.rows.length, t.rows[0].played]), [["playoffs", "Championship Round", 6, 36], ["playoffs", "Relegation Round", 8, 33], ["regular", "", 14, 26]]);
  assert.deepEqual(tables[0].rows.map((r) => r.points), [87, 69, 67, 62, 52, 51]);
  assert.deepEqual(tables[1].rows.map((r) => [r.position, r.points]).slice(-3), [[12, 35], [13, 33], [14, 5]]);
  assert.deepEqual(tables[2].rows.slice(0, 2).map((r) => r.points), [61, 53]);
});

test("D5 Cyprus: a closed calendar needs every regular and group match", () => {
  const games = season("cyprus-2025-26");
  const holes = [];
  for (const omitted of games) {
    if (splitTables(CYPRUS, games.filter((m) => m !== omitted), TODAY)) holes.push(omitted.id);
  }
  assert.deepEqual(holes, []);
});

test("D3 Cyprus: an ongoing draw can be partial but cannot supply a missing regular result", () => {
  const games = season("cyprus-2025-26").slice(0, -1).map((m) => ({ ...m, playoff: m.id >= 182 }));
  const day = games.at(-1).day;
  assert.deepEqual(splitTables(CYPRUS, games, day).map((t) => t.stage), ["playoffs", "playoffs", "regular"]);
  const next = games[182];
  const regular = games.find((m) => m.home.id === next.home.id && m.away.id === next.away.id);
  assert.equal(splitTables(CYPRUS, games.filter((m) => m !== regular), day), null);
});

test("D4 New Zealand: the national championship, without the regional leagues nor the final", () => {
  const [table, ...others] = splitTables(NEW_ZEALAND, season("new-zealand-2026"), TODAY);
  assert.equal(others.length, 0);
  assert.deepEqual(brief([table])[0][2].slice(0, 5), ["1 10 6-4-0 29:9 22", "2 10 6-2-2 21:11 20", "3 10 6-1-3 20:13 19", "4 10 5-1-4 26:10 16", "5 10 5-1-4 17:15 16"]);
  assert.equal(table.rows.length, 11);
  const [before] = splitTables(NEW_ZEALAND, season("new-zealand-2025"), TODAY);
  assert.ok(before.rows.length > 8 && before.rows.every((r) => r.played === before.rows.length - 1));
});

test("D5 a calendar with a hole, a season without a result, another league: no table rather than a wrong one", () => {
  const malta = season("malta-2025-26"), cyprus = season("cyprus-2025-26");
  assert.equal(splitTables(CYPRUS, cyprus.filter((m) => m.home.id !== "t_3" || m.away.id !== "t_5"), TODAY), null);
  assert.equal(splitTables(MALTA, malta.filter((_, n) => n !== 4 && n !== 120), "2026-04-06"), null);
  assert.equal(splitTables(MALTA, malta.map((m) => ({ ...m, status: "not_started" })), TODAY), null);
  assert.equal(splitTables("l_3FJFUl", malta, TODAY), null);
  assert.deepEqual(Object.keys(SPLIT_LEAGUES), [CYPRUS, MALTA, NEW_ZEALAND]);
});

test("Malta's head-to-head table is independent of the European decider", () => {
  const games = season("malta-2022-23");
  const [whole] = splitTables(MALTA, games, TODAY);
  assert.deepEqual(whole.rows.slice(3, 8).map((r) => [r.name, r.position, r.points]), [
    ["Paola Hibernians FC", 4, 46], ["Balzan FC", 5, 46], ["Mosta FC", 6, 46],
    ["Floriana FC", 7, 37], ["Valletta FC", 8, 37],
  ]);
  assert.deepEqual(splitTables(MALTA, games.slice(0, -1), TODAY), [whole]);
});

test("no missing league game can turn into an opening phase or be replaced by Malta's decider", () => {
  for (const [seasonName, count] of [["malta-2021-22", 162], ["malta-2022-23", 182], ["malta-2023-24", 182]]) {
    const matches = season(seasonName);
    const errors = [];
    for (let i = 0; i < count; i++) {
      if (splitTables(MALTA, matches.filter((_, n) => n !== i), TODAY)) errors.push(i);
    }
    assert.equal(errors.length, 0, seasonName + " holes accepted " + errors.slice(0, 3));
  }
});
