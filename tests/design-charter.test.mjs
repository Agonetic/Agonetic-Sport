// One art direction on the site, in the e-mails and in the images (docs/DESIGN.md): a chart may not bring its own colours.
import test from "node:test";
import assert from "node:assert/strict";
import { access, readFile, readdir } from "node:fs/promises";
import { count, handColours, RECORD } from "./support/hand-colours.mjs";

const read = (path) => readFile(new URL(`../${path}`, import.meta.url), "utf8");

test("DC-1 a colour written by hand is seen, a comment, a ticket or a link is not", () => {
  assert.equal(count(".a{color:#2262aa;fill:rgb(34 98 170 / .4)} .b{stroke:hsl(210 80% 35%)}"), 3);
  assert.equal(count('const c = "light-dark(#1d6fd6, #3b8eff)";'), 2);
  assert.equal(count("/* was #2262aa (#125) */ .a{color:var(--ink);mask:url(#abc)} // #fff"), 0);
  assert.equal(count(".a{background:color-mix(in srgb,var(--ink) 13%,transparent)}"), 0);
});

test("DC-2 no file writes more colours by hand than before", async () => {
  const record = JSON.parse(await readFile(RECORD, "utf8")), now = await handColours();
  const more = Object.entries(now).filter(([file, n]) => n > (record[file] ?? 0))
    .map(([file, n]) => `  dashboard/${file}: ${n}, at most ${record[file] ?? 0}`);
  assert.equal(more.length, 0, `Colours written by hand. Use a token or the crest's colour (docs/DESIGN.md):\n${more.join("\n")}\n` +
    "Only when the owner chose this colour on an image: raise the file's number in tests/support/hand-colours.json.");
});

test("DC-3 the guide is where each session reads it, and names only what exists", async () => {
  const guide = await read("docs/DESIGN.md");
  for (const path of ["AGENTS.md", "docs/EXPECTED_COMPLAINTS.md", "docs/brand/README.md"])
    assert.match(await read(path), /DESIGN\.md/, `${path} does not send to the guide`);
  for (const path of ["frontend/src/brand-tokens.css", "frontend/src/theme.css", "frontend/src/components/analysis-kit.jsx", "frontend/src/services/crest-colours.js", "frontend/src/server/alert-poster.js", "shared/mail-page.js", "shared/mail-poster.js"]) {
    assert.ok(guide.includes(path.split("/").at(-1)), `the guide no longer names ${path}`);
    await access(new URL(`../dashboard/${path}`, import.meta.url));
  }
  const source = new URL("../dashboard/frontend/src/", import.meta.url);
  const files = (await readdir(source, { recursive: true })).filter((file) => /\.(?:css|jsx?)$/.test(file));
  const site = (await Promise.all(files.map((file) => readFile(new URL(file, source), "utf8")))).join("\n");
  for (const [, token] of guide.matchAll(/`(--[a-z\d-]+)`/g))
    assert.ok(new RegExp(`["'\\s{;]${token}["'\\]]*\\s*[:\\]=]`).test(site), `${token} is not a token of the site`);
});
