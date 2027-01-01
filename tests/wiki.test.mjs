import test from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { SUPPORTED_LANGUAGES } from "../dashboard/frontend/src/i18n/config.js";
import { POOL_METRICS } from "../dashboard/shared/europe-pool.js";
import {
  WIKI_CATEGORY_ORDER,
  WIKI_ENTRIES,
  WIKI_QUICK_QUERIES,
} from "../dashboard/frontend/src/content/wiki-entries.js";
import { buildWikiData, wikiCopy } from "../dashboard/frontend/src/i18n/wiki-server.js";
import {
  countWikiByCategory,
  createWikiSearch,
  currentWikiTerm,
  filterWikiEntries,
  normalizeWikiText,
  splitHighlightSegments,
} from "../dashboard/frontend/src/services/wiki-search.js";

import { React, compile, renderToStaticMarkup } from "./support/render-component.mjs";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

test("WIKI-1: catalog has unique IDs, valid categories, valid related links, and complete FR/EN content", () => {
  assert.ok(WIKI_ENTRIES.length >= 50, `Expected comprehensive catalog, got ${WIKI_ENTRIES.length}`);
  const ids = new Set();
  const validCategories = new Set(WIKI_CATEGORY_ORDER);
  for (const entry of WIKI_ENTRIES) {
    assert.ok(entry.id && /^[a-z0-9-]+$/.test(entry.id), `Invalid entry id: ${entry.id}`);
    assert.ok(!ids.has(entry.id), `Duplicate wiki entry id: ${entry.id}`);
    ids.add(entry.id);
    assert.ok(validCategories.has(entry.category), `Invalid category on ${entry.id}: ${entry.category}`);
    assert.ok(typeof entry.notation === "string" && entry.notation.trim().length > 0, `Missing notation on ${entry.id}`);
    assert.ok(Array.isArray(entry.aliases) && entry.aliases.length > 0, `Missing aliases on ${entry.id}`);
    for (const lang of ["fr", "en"]) {
      const body = entry[lang];
      assert.ok(body && body.title.trim().length > 0, `Missing ${lang}.title on ${entry.id}`);
      assert.ok(body.summary.trim().length > 20, `Missing ${lang}.summary on ${entry.id}`);
      assert.ok(body.howToRead.trim().length > 10, `Missing ${lang}.howToRead on ${entry.id}`);
      assert.ok(body.where.trim().length > 0, `Missing ${lang}.where on ${entry.id}`);
    }
  }
  for (const entry of WIKI_ENTRIES) {
    for (const rel of entry.related || []) {
      assert.ok(ids.has(rel), `Broken related term "${rel}" on "${entry.id}"`);
      assert.notEqual(rel, entry.id, `Self-referencing related term on "${entry.id}"`);
    }
  }
  for (const lang of ["fr", "en"]) {
    assert.ok(WIKI_QUICK_QUERIES[lang].length >= 6, `Missing quick queries for ${lang}`);
  }
});

test("the field tilt guide describes the club indicator's opposition-half passes", () => {
  assert.equal(POOL_METRICS.fieldTilt.get([{ own: { oppHalfPasses: 250 }, opp: { oppHalfPasses: 150 } }]), 62.5);
  for (const [lang, zone] of [["fr", /moitié de terrain adverse/], ["en", /opposition half/]]) {
    const entry = buildWikiData(lang).entries.find(item => item.id === "field-tilt");
    assert.match(entry.summary, zone);
    assert.doesNotMatch([entry.summary, entry.howToRead, ...entry.aliases].join(" "), /tiers|third/i);
  }
});

test("WIKI-2: search ranks exact notations, French/English aliases, and accent-insensitive queries accurately", () => {
  const { entries } = buildWikiData("fr");

  const xg = filterWikiEntries(entries, { query: "xG" });
  assert.ok(xg.length > 0);
  assert.equal(xg[0].id, "xg", `Expected "xg" first for query "xG", got ${xg[0].id}`);

  const scoreVega = filterWikiEntries(entries, { query: "score agonetic" });
  assert.equal(scoreVega[0].id, "score-agonetic", `Expected "score-agonetic" first, got ${scoreVega[0]?.id}`);

  const noteVega = filterWikiEntries(entries, { query: "note /10" });
  assert.equal(noteVega[0].id, "note-agonetic", `Expected "note-agonetic" first, got ${noteVega[0]?.id}`);

  const ppda = filterWikiEntries(entries, { query: "PPDA" });
  assert.equal(ppda[0].id, "ppda");

  const accentFree = filterWikiEntries(entries, { query: "buts evites" });
  assert.equal(accentFree[0].id, "buts-evites");

  const englishOnFrPage = filterWikiEntries(entries, { query: "expected assists" });
  assert.equal(englishOnFrPage[0].id, "xa");

  const compactCompound = filterWikiEntries(entries, { query: "ballondor" });
  assert.equal(compactCompound[0].id, "ballon-dor");

  const singleLetterCode = filterWikiEntries(entries, { query: "BP" });
  assert.equal(singleLetterCode[0].id, "abreviations-classement");

  const byCategory = filterWikiEntries(entries, { query: "", category: "expected" });
  assert.ok(byCategory.length >= 8);
  assert.ok(byCategory.every((e) => e.category === "expected"));

  const counts = countWikiByCategory(entries, "xG");
  assert.equal(counts.all, xg.length);
  assert.ok((counts.expected || 0) >= 6);

  const empty = filterWikiEntries(entries, { query: "zzzz-inexistant-term" });
  assert.deepEqual(empty, []);
});

test("WIKI-3: splitHighlightSegments preserves original characters and highlights accent-insensitively", () => {
  assert.equal(normalizeWikiText("Buts évités (PSxG − B)"), "buts evites psxg b");
  const segs = splitHighlightSegments("Buts évités par le gardien", "evites");
  assert.equal(segs.map((s) => s.text).join(""), "Buts évités par le gardien");
  assert.ok(segs.some((s) => s.match && s.text === "évités"), `Expected "évités" highlighted: ${JSON.stringify(segs)}`);

  // Single-character query must not highlight inside unrelated words.
  const singleSegs = splitHighlightSegments("B : buts · PD : passes", "b");
  assert.equal(singleSegs.filter((s) => s.match).map((s) => s.text).join(","), "B");
});

test("WIKI-4: all 8 locales have complete chrome, categories, metadata, and strict server-only boundary", () => {
  for (const lang of SUPPORTED_LANGUAGES) {
    const data = buildWikiData(lang);
    assert.equal(data.lang, lang);
    assert.equal(data.categories.length, WIKI_CATEGORY_ORDER.length);
    assert.equal(data.entries.length, WIKI_ENTRIES.length);
    assert.ok(data.copy.metaTitle.trim().length > 0);
    assert.ok(data.copy.metaDescription.trim().length > 0);
    assert.ok(data.copy.searchPlaceholder.trim().length > 0);
    for (const catId of WIKI_CATEGORY_ORDER) {
      assert.ok(wikiCopy(lang).categories[catId]?.title, `${lang} missing category title for ${catId}`);
      assert.ok(wikiCopy(lang).categories[catId]?.short, `${lang} missing short category label for ${catId}`);
    }
    if (lang === "fr" || lang === "en") {
      assert.equal(data.copy.referenceNotice, "");
    } else {
      assert.ok(data.copy.referenceNotice.length > 0, `${lang} should show localized referenceNotice`);
    }
  }

  // Server-only modules must never be imported by "use client" files.
  const walk = (dir) =>
    readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) return walk(full);
      return /\.(js|jsx|mjs)$/.test(entry.name) ? [full] : [];
    });
  const badImports = [];
  for (const file of [
    ...walk(path.join(ROOT, "dashboard/frontend/src")),
    ...walk(path.join(ROOT, "dashboard/frontend/app")),
  ]) {
    const src = readFileSync(file, "utf8");
    if (/^["']use client["']/.test(src.trimStart()) && /(?:wiki-server|wiki-entries)/.test(src)) {
      badImports.push(path.relative(ROOT, file));
    }
  }
  assert.deepEqual(badImports, [], `Client files must not import wiki-server/wiki-entries: ${badImports}`);
});

test("WIKI-5: links and searches from before the brand's new name still find their entry", () => {
  const { entries } = buildWikiData("fr");
  const ids = new Set(entries.map((entry) => entry.id));
  for (const former of ["score-vega", "note-vega", "elo-vega", "indice-vega-club", "indice-vega-role", "xg-vega"]) {
    assert.ok(!ids.has(former), `${former} should carry the new name`);
    assert.ok(ids.has(currentWikiTerm(former)), `the former link #${former} leads nowhere`);
  }
  assert.equal(filterWikiEntries(entries, { query: "score vega" })[0].id, "score-agonetic");
  assert.equal(currentWikiTerm("Las Vegas"), "Las Vegas");
});

/** The wiki page in a browser at `address`: its state is kept from one drawing to the next, and its effects run. */
async function openWiki(t, address, writeText, data = buildWikiData("fr")) {
  const { hash, search, origin, pathname } = new URL(address, "https://site.example");
  const quiet = { addEventListener() {}, removeEventListener() {} };
  const visited = [];
  const own = {
    window: { ...quiet, location: { hash, search, origin, pathname }, history: { replaceState: (_state, _title, to) => visited.push(to) }, requestAnimationFrame() {} },
    document: { ...quiet, getElementById: () => null, querySelectorAll: () => [] },
    navigator: { clipboard: writeText && { writeText } },
  };
  t.mock.timers.enable({ apis: ["setTimeout"] });
  for (const [name, value] of Object.entries(own)) {
    const before = Object.getOwnPropertyDescriptor(globalThis, name);
    Object.defineProperty(globalThis, name, { value, configurable: true });
    t.after(() => (before ? Object.defineProperty(globalThis, name, before) : delete globalThis[name]));
  }
  const kept = [], effects = [];
  let slot = 0;
  const react = {
    ...React,
    useState(initial) {
      const i = slot++;
      if (!(i in kept)) kept[i] = initial;
      return [kept[i], (value) => (kept[i] = value)];
    },
    useEffect: (run) => effects.push(run),
    createElement(type, props, ...children) {
      if (props?.onCopyLink) react.copy = props.onCopyLink;
      if (props?.onJumpToTerm) react.jump = props.onJumpToTerm;
      return React.createElement(type, props, ...children);
    },
  };
  const { default: WikiExplorer } = await compile("components/WikiExplorer.jsx", {
    react,
    "lucide-react": new Proxy({}, { get: () => () => null }),
    "../services/wiki-search.js": await import("../dashboard/frontend/src/services/wiki-search.js"),
  });
  const { categories, entries, quickQueries, copy } = data;
  const Page = () => ((slot = 0), WikiExplorer({ categories, entries, quickQueries, copy }));
  const draw = () => renderToStaticMarkup(React.createElement(Page));
  draw();
  for (const run of effects.splice(0)) run();
  return { draw, visited, copied: () => draw().includes(`title="${copy.copied}"`), jump: (id) => react.jump(id), copyLink: (id) => react.copy(id) };
}
const settled = () => new Promise((resolve) => setImmediate(resolve));

test("WIKI-6: « copied » is said only of a link the browser has copied", async (t) => {
  const written = [];
  const page = await openWiki(t, "/wiki", async (url) => void written.push(url));
  page.copyLink("score-agonetic");
  await settled();
  assert.deepEqual(written, ["https://site.example/wiki#score-agonetic"]);
  assert.ok(page.copied());
});

for (const [why, writeText] of [["refuses the copy", async () => { throw new Error("NotAllowedError"); }], ["has no clipboard", null]])
  test(`WIKI-6: nothing is said when the browser ${why}; the address bar still gets the link`, async (t) => {
    const page = await openWiki(t, "/wiki", writeText);
    page.copyLink("score-agonetic");
    await settled();
    assert.ok(!page.copied(), "« copied » is shown");
    assert.deepEqual(page.visited, ["#score-agonetic"]);
  });

for (const [address, target] of [["/wiki#100%", null], ["/wiki#score%2Dagonetic", "score-agonetic"]])
  test(`WIKI-7: ${address} opens the glossary${target ? " at its entry" : ""}`, async (t) => {
    const html = (await openWiki(t, address, null)).draw();
    assert.match(html, /id="score-agonetic"/);
    assert.equal(html.match(/id="([^"]*)" class="wiki-entry is-target"/)?.[1] ?? null, target);
  });

test("WIKI-8: the explorer reads search fields only once for both the ranking and the category counts", async (t) => {
  const data = buildWikiData("fr");
  let reads = 0;
  data.entries = data.entries.map(({ aliases, ...entry }) => ({
    ...entry,
    get aliases() {
      reads += 1;
      return aliases;
    },
  }));
  const page = await openWiki(t, "/wiki?q=xG", null, data);
  assert.equal(reads, 0, "opening the unfiltered glossary should not prepare a search");
  const html = page.draw();
  assert.match(html, /<mark class="wiki-mark">xG<\/mark>/);
  assert.equal(reads, data.entries.length);
});

test("WIKI-9: consecutive searches reuse the catalog and preserve ranked identities, ties and category totals", () => {
  let reads = 0;
  const entries = ["first", "second", "third"].map((id, i) => ({
    id,
    title: i === 2 ? "goals" : "buts",
    category: i === 1 ? "b" : "a",
    get aliases() {
      reads += 1;
      return ["goals", "buts"];
    },
  }));
  const search = createWikiSearch(entries);
  assert.equal(search(" + "), entries);
  assert.equal(reads, 0);
  const hits = search("goals");
  assert.deepEqual(hits.map((e) => e.id), ["third", "first", "second"]);
  assert.equal(hits[0], entries[2]);
  assert.deepEqual(countWikiByCategory(hits), { all: 3, a: 2, b: 1 });
  assert.deepEqual(filterWikiEntries(hits, { category: "a" }).map((e) => e.id), ["third", "first"]);
  assert.equal(search(""), entries);
  assert.deepEqual(search("absent"), []);
  assert.equal(search("buts")[0], entries[0]);
  assert.equal(reads, entries.length);
});

test("WIKI-10: highlighting keeps original offsets across accents, expanded letters and non-Latin text", () => {
  const marked = (text, query) => {
    const segments = splitHighlightSegments(text, query);
    assert.equal(segments.map((s) => s.text).join(""), text);
    return segments.filter((s) => s.match).map((s) => s.text);
  };
  assert.deepEqual(marked("Buts e\u0301vite\u0301s et œuvres", "evites oeuvres"), ["e\u0301vite\u0301s", "œuvres"]);
  assert.deepEqual(marked("🏟️ xG et œuvres", "xg oeuvres"), ["xG", "œuvres"]);
  assert.deepEqual(marked("Être et être", "etre"), ["Être", "être"]);
  assert.deepEqual(marked("ΟΔΥΣΣΕΥΣ", "ευσ"), ["ΕΥΣ"]);
  assert.deepEqual(marked("xG + xA ⚽ 🥅", "xg + xa"), ["xG", "xA"]);
});

test("the club index guide lists the six weights including defence", () => {
  for (const lang of SUPPORTED_LANGUAGES) {
    const { summary } = buildWikiData(lang).entries.find(entry => entry.id === "indice-agonetic-club");
    assert.match(summary, /(?:défense|defence)\s*\(?30\s*%/i, lang);
    assert.deepEqual([...summary.matchAll(/(\d+)\s*%/g)].map(match => Number(match[1])), [30, 30, 15, 10, 5, 10], lang);
  }
});

test("searching the former brand highlights the same glossary result as the current name", () => {
  const { entries } = buildWikiData("fr");
  const [first] = filterWikiEntries(entries, { query: "vega" });
  assert.equal(first.id, "xg-agonetic");
  const current = splitHighlightSegments(first.title, "Agonetic");
  assert.ok(current.some(s => s.match));
  assert.deepEqual(splitHighlightSegments(first.title, "VEGA"), current);
});

for (const action of ["jump", "copyLink"])
  test(`a term address from ${action} drops only the old search`, async (t) => {
    const address = "/wiki?lang=fr&q=ppda&via=help&q=old";
    const page = await openWiki(t, address, null);
    assert.doesNotMatch(page.draw(), /id="pressing-haut-5s"/);
    page[action]("pressing-haut-5s");
    const saved = new URL(page.visited.at(-1), "https://site.example" + address);
    assert.equal(saved.pathname + saved.search + saved.hash, "/wiki?lang=fr&via=help#pressing-haut-5s");
    if (action === "jump") assert.match(page.draw(), /id="pressing-haut-5s"/);
  });
