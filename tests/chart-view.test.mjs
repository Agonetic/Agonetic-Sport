// The page of a chart inside Claude and ChatGPT (backend/assistant/src/mcp/chart-view.mjs) is written from the site's own
// chart and words: after a change to one of them, it is written again.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { chartModule } from "../backend/assistant/src/mcp/view/build.mjs";

test("the page of a chart is the one its sources give", () => {
  const written = fs.readFileSync(new URL("../backend/assistant/src/mcp/chart-view.mjs", import.meta.url), "utf8");
  assert.ok(written === chartModule(), "run: node backend/assistant/src/mcp/view/build.mjs");
});
