// Counts the colours written by hand in the site, its e-mails and its images (docs/DESIGN.md).
// `node tests/support/hand-colours.mjs --write` records the count after a clean-up; it never raises one.
import { access, readFile, readdir, writeFile } from "node:fs/promises";
import { pathToFileURL } from "node:url";

export const ROOT = new URL("../../dashboard/", import.meta.url);
export const RECORD = new URL("./hand-colours.json", import.meta.url);

/** Where a colour is allowed: the tokens themselves, and marks that belong to someone else (flags, logos). */
const ALLOWED = /(?:^|\/)(?:brand-tokens\.css|theme\.css|(?:national-|country-)?flags?[^/]*\.(?:css|js)|brand-mark\.js|[^/]*(?:logo|broadcaster)[^/]*)$/i;
const SKIPPED = new Set(["node_modules", "public", "flags", "patches", "scripts", "i18n"]);
const COLOUR = /(?<![\w&/#])#(?:[\da-f]{8}|[\da-f]{6}|[\da-f]{3,4})(?![\w-])|\b(?:rgba?|hsla?|oklch|oklab)\(\s*[\d.]/gi;

/** A comment may name a colour or a ticket (#125), and a link an id, without drawing anything. */
const code = (text) => text.replace(/\/\*[\s\S]*?\*\/|url\([^)]*\)/g, "").replace(/(^|[^:"'`\\])\/\/[^\n]*/g, "$1");
export const count = (text) => code(text).match(COLOUR)?.length ?? 0;

export async function handColours(root = ROOT) {
  const found = {};
  const walk = async (folder, path) => {
    for (const entry of await readdir(folder, { withFileTypes: true })) {
      if (entry.name.startsWith(".") || SKIPPED.has(entry.name)) continue;
      const here = path + entry.name;
      if (entry.isDirectory()) await walk(new URL(`${entry.name}/`, folder), `${here}/`);
      else if (/\.(?:css|m?js|jsx)$/.test(entry.name) && !ALLOWED.test(here)) {
        const colours = count(await readFile(new URL(entry.name, folder), "utf8"));
        if (colours) found[here] = colours;
      }
    }
  };
  await walk(root, "");
  return Object.fromEntries(Object.entries(found).sort(([a], [b]) => (a < b ? -1 : 1)));
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const now = await handColours();
  if (process.argv.includes("--write")) {
    const before = JSON.parse(await readFile(RECORD, "utf8"));
    const kept = {};
    for (const [file, n] of Object.entries(before)) {
      // A file of a branch that is not merged yet keeps its number.
      const here = await access(new URL(file, ROOT)).then(() => true, () => false);
      const left = here ? Math.min(n, now[file] ?? 0) : n;
      if (left) kept[file] = left;
    }
    await writeFile(RECORD, `${JSON.stringify(kept, null, 2)}\n`);
  }
  console.log(`${Object.values(now).reduce((a, b) => a + b, 0)} colours written by hand in ${Object.keys(now).length} files`);
}
