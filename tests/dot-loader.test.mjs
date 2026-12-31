// The site's moving waiting signs come from Dot Matrix alone (owner, 31 December 2026): components/DotLoader.jsx.
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { React, compile, renderToStaticMarkup } from "./support/render-component.mjs";

const SRC = path.join(path.dirname(fileURLToPath(import.meta.url)), "../dashboard/frontend/src");
const sources = (pattern) =>
  fs.readdirSync(SRC, { recursive: true }).filter((file) => pattern.test(file)).map((file) => [file, fs.readFileSync(path.join(SRC, file), "utf8")]);

test("the sign draws the inward spiral, says nothing by itself and keeps the words of the wait beside it", async () => {
  const { default: DotLoader } = await compile("components/DotLoader.jsx", {});
  const alone = renderToStaticMarkup(React.createElement(DotLoader));
  const ranks = [...alone.matchAll(/--rank:(\d+)/g)].map((match) => +match[1]);
  assert.deepEqual(
    [0, 5, 10, 15, 20].map((from) => ranks.slice(from, from + 5)),
    [
      [0, 1, 2, 3, 4],
      [15, 16, 17, 18, 5],
      [14, 23, 24, 19, 6],
      [13, 22, 21, 20, 7],
      [12, 11, 10, 9, 8],
    ],
  );
  assert.match(alone, /^<span[^>]* aria-hidden="true">/);
  const said = renderToStaticMarkup(React.createElement(DotLoader, null, "Chargement…"));
  assert.equal(said.replace(/<[^>]+>/g, ""), "Chargement…");
});

test("no other sign turns while something loads", () => {
  for (const [file, text] of sources(/\.jsx?$/)) assert.doesNotMatch(text, /\bLoader(2|Circle|Pinwheel)?\b[^;]*from "lucide-react"/, file);
  for (const [file, text] of sources(/\.css$|-styles\.js$/)) assert.doesNotMatch(text, /rotate\((360deg|1turn)\)/, file);
});
