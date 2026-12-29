// An item opened from its own list starts at its top (FAILURE_MODES_OPEN_AT_TOP.md): for the router, /nations and
// /nations?id=… are one page, and it scrolled to no top.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import {
  opensFromList,
  pageIdentity,
} from "../dashboard/frontend/src/services/back-navigation.js";

const opens = (from, to) => opensFromList(pageIdentity(from), pageIdentity(to));

test("an item opened from its list, whatever the filters, is a page to start at its top", () => {
  assert.ok(opens("/nations", "/nations?season=2026%2F2027&focus=europe&id=t_3Rr7NK"));
  assert.ok(opens("/nations/?season=2025%2F2026", "/nations?id=t_3Rr7NK"));
  assert.ok(opens("/archives?ap=3", "/archives?ap=3&m=g%3Aeng-fa-cup%3A2024-11-04%3A242"));
});

test("the list itself, an item left for another and a first page keep the scroll", () => {
  assert.ok(!opens("/nations?id=t_3Rr7NK", "/nations"));
  assert.ok(!opens("/nations", "/nations?season=2025%2F2026"));
  assert.ok(!opens("/nations?id=t_3Rr7NK", "/nations?id=t_486gYN"));
  assert.ok(!opens("/nations?id=t_3Rr7NK", "/nations?id=t_3Rr7NK&nationView=matches"));
  assert.ok(!opens("/clubs", "/nations?id=t_3Rr7NK"));
  // The hook's first reading: no page before it, a link opened from outside or a reload keeps its place.
  assert.ok(!opensFromList("", pageIdentity("/nations?id=t_3Rr7NK")));
});

test("the two lists whose items share their address use it", async () => {
  for (const view of ["NationsPage", "ArchivesPage"]) {
    const source = await fs.readFile(
      new URL(`../dashboard/frontend/src/views/${view}.jsx`, import.meta.url),
      "utf8",
    );
    assert.match(source, /^ {2}useItemTop\(\);$/m, view);
  }
});
