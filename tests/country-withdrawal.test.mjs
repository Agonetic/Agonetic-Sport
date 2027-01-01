import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

test("public archive excludes withdrawn NZ competitions, retaining other credited results", () => {
  const data = (file) =>
    readFileSync(
      new URL("../dashboard/frontend/public/data/" + file, import.meta.url),
      "utf8",
    );
  const { matches } = JSON.parse(data("reviewed-score-sheets.json"));
  const credits = data("league-goals-credits.txt");
  assert.ok(matches.m_v0817578);
  assert.ok(matches.m_v0817635);
  for (const [id, sheet] of Object.entries(matches)) {
    assert.ok(!["l_v0000313", "l_v0000314"].includes(sheet.leagueId), id);
    assert.ok(credits.includes(id), id);
  }
  assert.doesNotMatch(
    credits,
    /New Zealand National League|NZ Chatham Cup|m_v0817768/,
  );
});
