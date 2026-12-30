// A browser that kept an older text file showed « scout.gap » on every card of a new screen (28 December 2026): the
// site asks for each file with the version of the texts, so a copy kept before a deployment is never read after it.
import assert from "node:assert/strict";
import { cpSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { textFile } from "../dashboard/frontend/src/i18n/text-file.js";
import { textsVersion } from "../dashboard/frontend/src/server/texts-version.js";
import { toolTexts } from "../dashboard/frontend/src/services/again.js";

const FRONTEND = fileURLToPath(new URL("../dashboard/frontend/", import.meta.url));
const TEXTS = path.join(FRONTEND, "public/i18n");

test("the version changes with any text, and only then", () => {
  const copy = mkdtempSync(path.join(tmpdir(), "texts-"));
  try {
    cpSync(TEXTS, copy, { recursive: true });
    assert.match(textsVersion(TEXTS), /^[0-9a-f]{10}$/);
    assert.equal(textsVersion(copy), textsVersion(TEXTS));
    const file = path.join(copy, "tools/ru.json");
    writeFileSync(file, readFileSync(file, "utf8").replace("{", '{"new.text":"…",'));
    assert.notEqual(textsVersion(copy), textsVersion(TEXTS));
  } finally {
    rmSync(copy, { recursive: true });
  }
});

test("the build freezes the version, and the address carries it", async (t) => {
  const { default: config } = await import("../dashboard/frontend/next.config.mjs");
  const version = config.env.NEXT_PUBLIC_TEXTS_VERSION;
  assert.equal(version, textsVersion(TEXTS));
  process.env.NEXT_PUBLIC_TEXTS_VERSION = version;
  t.after(() => delete process.env.NEXT_PUBLIC_TEXTS_VERSION);
  assert.equal(textFile("core", "de"), `/i18n/core/de.json?v=${version}`);
  const asked = [];
  const fetcher = async (url) => (asked.push(url), new Response("{}"));
  await toolTexts("fr", { fetcher });
  assert.deepEqual(asked, [`/i18n/tools/fr.json?v=${version}`]);
});

test("no file of the site writes the address of a text file itself", () => {
  const wrong = [];
  for (const folder of ["src", "app"])
    for (const name of readdirSync(path.join(FRONTEND, folder), { recursive: true }))
      if (/\.(jsx?|mjs|ts)$/.test(name) && !name.endsWith("text-file.js") && /["'`]\/i18n\//.test(readFileSync(path.join(FRONTEND, folder, name), "utf8")))
        wrong.push(name);
  assert.deepEqual(wrong, []);
});

test("the texts version uses only published dictionaries even with local directory metadata", () => {
  const copy = mkdtempSync(path.join(tmpdir(), "texts-"));
  try {
    cpSync(TEXTS, copy, { recursive: true });
    const version = textsVersion(copy);
    writeFileSync(path.join(copy, ".DS_Store"), "Finder");
    writeFileSync(path.join(copy, "tools/.DS_Store"), "Finder");
    assert.equal(textsVersion(copy), version);
  } finally {
    rmSync(copy, { recursive: true });
  }
});
