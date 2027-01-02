// Where the analysis tools live (docs/FAILURE_MODES_TOOLS.md § 7 and 8), written before the code.
import assert from "node:assert/strict";
import test from "node:test";
import { isCurrent, itemHref, SECTIONS } from "../dashboard/frontend/src/components/navigation.js";
import { closest, duelHref, pairs, readDuel, replaceIn } from "../dashboard/frontend/src/services/duel.js";
import { playerDirectoryView } from "../dashboard/frontend/src/services/player-leaderboard.js";
import { clearState } from "../dashboard/frontend/src/services/tool-state.js";

const items = SECTIONS.flatMap((section) => section.items || []),
  item = (key) => items.find((i) => i.key === key),
  lit = (path, query) => items.filter((i) => isCurrent(path, i, new URLSearchParams(query))).map((i) => i.key);
const href = (page) => `${page}?season=2026%2F2027&playersView=finds&clubsView=styles`;

test("PL-1 the tools of the players and clubs pages are in the menus", () => {
  assert.deepEqual(SECTIONS.find((s) => s.key === "players").items.map((i) => i.key), ["players", "finds", "replace", "compare", "transfer", "player-ranking"]);
  assert.deepEqual(SECTIONS.find((s) => s.key === "teams").items.map((i) => i.key), ["clubs", "nations", "styles"]);
  for (const view of ["finds", "compare", "transfer", "replace", "lists"]) assert.equal(playerDirectoryView(view), view);
  assert.equal(playerDirectoryView("anything"), "table");
});

test("the players menu follows the effective comparison, including links without a view", () => {
  const pair = "duel=p_217YMB,p_0pG7uM";
  for (const [query, expected] of [
    [pair, "compare"],
    [pair + "&playersView=finds", "compare"],
    ["duel=p_217YMB", "compare"],
    ["duel=p_217YMB&playersView=transfer", "transfer"],
    ["duel=bad&playersView=finds", "finds"],
    [pair + "&id=p_217YMB&playersView=compare", "players"],
  ]) assert.deepEqual(lit("/joueurs/", query), [expected], query);
});

test("PL-2 one page is lit, and each link opens its own view", () => {
  assert.deepEqual(lit("/joueurs/", ""), ["players"]);
  assert.deepEqual(lit("/joueurs/", "playersView=finds"), ["finds"]);
  assert.deepEqual(lit("/joueurs/", "playersView=compare&duel=p_217YMB"), ["compare"]);
  assert.deepEqual(lit("/joueurs/", "playersView=transfer&joueur=p_217YMB"), ["transfer"]);
  assert.deepEqual(lit("/joueurs/", "playersView=replace"), ["replace"]);
  assert.deepEqual(lit("/clubs/", "clubsView=styles"), ["styles"]);
  assert.deepEqual(lit("/clubs/", "clubsView=opposition"), ["clubs"]);
  assert.deepEqual(lit("/power-ranking/", "tab=nations"), ["power-nations"]);
  assert.deepEqual(items.filter((i) => isCurrent("/joueurs/", i)).map((i) => i.key), ["players"]);
  const query = (key) => new URL(itemHref(href, item(key)), "https://x.test").searchParams;
  assert.equal(query("finds").get("playersView"), "finds");
  assert.equal(query("compare").get("playersView"), "compare");
  assert.equal(query("replace").get("playersView"), "replace");
  assert.equal(query("transfer").get("playersView"), "transfer");
  assert.equal(query("players").get("playersView"), null);
  assert.equal(query("clubs").get("clubsView"), null);
  assert.equal(query("styles").get("clubsView"), "styles");
  assert.equal(query("players").get("season"), "2026/2027");
});

test("PL-3 the players an address compares", () => {
  assert.deepEqual(readDuel("p_217YMB,p_0pG7uM"), ["p_217YMB", "p_0pG7uM"]);
  assert.deepEqual(readDuel("p_217YMB"), ["p_217YMB"]);
  assert.deepEqual(readDuel("p_217YMB,p_217YMB, p_x,t_1cpjqO,p_v0000001"), ["p_217YMB", "p_v0000001"]);
  assert.equal(readDuel("p_aaaaaa,p_bbbbbb,p_cccccc,p_dddddd,p_eeeeee").length, 4);
  for (const none of [null, undefined, "", ","]) assert.deepEqual(readDuel(none), []);
  const f = { href: (page, params) => `${page}?${new URLSearchParams(params)}` };
  assert.equal(duelHref(f, "p_217YMB", "p_0pG7uM"), "/joueurs/?playersView=compare&duel=p_217YMB%2Cp_0pG7uM");
  assert.equal(duelHref(f, "p_217YMB"), "/joueurs/?playersView=compare&duel=p_217YMB");
});

test("PL-4 changing a side keeps the other in its place", () => {
  assert.deepEqual(replaceIn(["a", "b"], 0, "c"), ["c", "b"]);
  assert.deepEqual(replaceIn(["a", "b"], 1, "c"), ["a", "c"]);
  assert.deepEqual(replaceIn(["a"], 1, "c"), ["a", "c"]);
  assert.deepEqual(replaceIn([], 0, "c"), ["c"]);
  // Choosing the other side's player swaps them: never the same one twice.
  assert.deepEqual(replaceIn(["a", "b"], 0, "b"), ["b", "a"]);
});

test("LK-6 leaving a tool takes only its own settings out of the address", () => {
  const shape = { poste: "O", moins: [900, 180, 2100] };
  assert.equal(clearState(shape, "?season=2026%2F2027&playersView=table&poste=M&moins=300"), "?season=2026%2F2027&playersView=table");
  assert.equal(clearState(shape, "?poste=M"), "");
  assert.equal(clearState(shape, ""), "");
});

const ranked = [["a", "winger", 80], ["b", "centre_back", 79], ["c", "winger", 78], ["d", "winger", 77, true], ["e", "centre_back", 70], ["f", "winger", 60], ["g", "goalkeeper", 59]].map(([playerId, positionKey, score, provisional]) => ({ playerId, positionKey, score, provisional: !!provisional }));

test("PL-10 pairs follow each other at their position, each player once", () => {
  const ids = (list) => list.map((pair) => pair.map((r) => r.playerId).join(""));
  // Nine points apart, two centre-backs are no close call.
  assert.deepEqual(ids(pairs(ranked, 10)), ["ac"]);
  assert.deepEqual(ids(pairs([...ranked, { playerId: "h", positionKey: "goalkeeper", score: 58 }], 10)), ["ac", "gh"]);
  assert.deepEqual(ids(pairs(ranked, 1)), ["ac"]);
  for (const none of [undefined, null, []]) assert.deepEqual(pairs(none, 3), []);
});

test("PL-10 the nearest by score, never himself nor a provisional rank", () => {
  const wingers = ranked.filter((r) => r.positionKey === "winger");
  assert.deepEqual(closest(wingers, "c", 5).map((r) => r.playerId), ["a", "f"]);
  assert.deepEqual(closest(wingers, "c", 1).map((r) => r.playerId), ["a"]);
  assert.deepEqual(closest(wingers, "zz", 5), []);
  assert.deepEqual(closest(undefined, "c", 5), []);
});
