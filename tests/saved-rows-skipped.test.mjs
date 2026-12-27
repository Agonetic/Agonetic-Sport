// « Favoris »: the browser skips the saved rows far from the screen (docs/audits/2026-12-26/FAILURE_MODES_SAVED_ROWS_SKIPPED.md).
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const css = readFileSync(
  new URL("../dashboard/frontend/src/favorites.css", import.meta.url),
  "utf8",
);

test("the rows far from the screen are skipped, with their height and room for the focus ring", () => {
  const [, rule] =
    /\.favorites-rows > li:nth-child\(n \+ 41\) \{([^}]*)\}/.exec(css) || [];
  assert.match(rule || "", /content-visibility: auto;/);
  assert.match(rule, /contain-intrinsic-size: auto [\d.]+px;/);
  assert.match(rule, /overflow-clip-margin: \d+px;/);
});

test("the rows of a usual list, and those on screen first, are never skipped", () => {
  const skipped = [
    ...css.matchAll(/([^{}]*)\{[^}]*content-visibility:[^}]*\}/g),
  ];
  assert.equal(skipped.length, 1);
});
