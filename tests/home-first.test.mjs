// The page takes its place as soon as its HTML is read, not 300 ms after its skeleton was drawn
// (docs/audits/2026-12-27/FAILURE_MODES_HOME_FIRST.md, HF-1 to HF-4), with the script that React's real server sends.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import path from "node:path";
import vm from "node:vm";
import { createRequire } from "node:module";
import { compile, React, root } from "./support/render-component.mjs";

const { renderToReadableStream } = createRequire(path.join(root, "dashboard/package.json"))("react-dom/server.edge");
const site = (file) => import(path.join(root, "dashboard/frontend/src", file));
const h = React.createElement;
globalThis.React = React; // Next's own compiler needs no import of it to draw

const never = () => null;
const module = (part) => ({ __esModule: true, default: part });

/** The layout under every page, in `lang`: the scripts of its head. */
async function headScripts(lang) {
  const from = "../../../../src/", file = "../app/(locale)/loc/[lang]/layout.jsx";
  // The site's own modules that the layout imports, as they are: it gains one now and then.
  const source = await fs.readFile(path.join(root, "dashboard/frontend/src", file), "utf8");
  const real = [...source.matchAll(/ from "[./]+\/src\/((?:services|i18n)\/[\w-]+\.js|brand-config\.js)";/g)].map((found) => found[1]);
  const { default: Layout } = await compile(file, {
    ...Object.fromEntries(await Promise.all(real.map(async (name) => [from + name, await site(name)]))),
    [`${from}data-url.js`]: { apiUrl: () => "" },
    [`${from}i18n/server-messages.js`]: { loadServerCoreMessages: async () => ({}) },
    [`${from}i18n/I18nProvider.jsx`]: { I18nProvider: ({ children }) => children },
    [`${from}services/plan-access.js`]: { paywallMode: () => "" },
    ...Object.fromEntries(["Consent", "ThemeRecovery", "PlanPreview"].map((name) => [`${from}components/${name}.jsx`, module(never)])),
    "../../../providers.jsx": module(never),
    "../../../shell-fallback.jsx": module(never),
  });
  const { props } = await Layout({ params: Promise.resolve({ lang }), children: null });
  const head = React.Children.toArray(props.children).find((part) => part.type === "head");
  return new Map(React.Children.toArray(head.props.children).filter((part) => part.type === "script" && part.props.id)
    .map((part) => [part.props.id, part.props.dangerouslySetInnerHTML.__html]));
}

/** The scripts that React's server sends for a page too large to come in one piece, as the home is. */
async function reactScripts() {
  const lines = (word) => Array.from({ length: 400 }, (_, i) => h("p", { key: i }, `${word} ${i}, a line long enough to weigh what a real one does`));
  const stream = await renderToReadableStream(h("html", null, h("body", null, h(React.Suspense, { fallback: h("div", null, lines("skeleton")) }, h("main", null, lines("content"))))));
  await stream.allReady;
  const html = await new Response(stream).text();
  assert.match(html, /<div hidden id="S:0">/, "React no longer sends a large page apart: the script of the head can go");
  return [...html.matchAll(/<script[^>]*>([^]*?)<\/script>/g)].map((found) => found[1]);
}

/** How long React's script then waits before it puts the page in its place; `drawn`: a frame of the skeleton came first. */
async function wait({ drawn = true, own = true, now = 400 } = {}) {
  const waits = [], part = () => ({ previousSibling: { data: "$?" }, parentNode: { removeChild() {} } });
  const page = vm.createContext({
    performance: { now: () => now },
    setTimeout: (_, delay) => waits.push(delay),
    requestAnimationFrame: (frame) => (drawn ? frame() : waits.push("the next frame")),
    document: { getElementById: part, querySelectorAll: () => [] },
  });
  page.window = page;
  if (own) vm.runInContext((await headScripts("fr")).get("vega-page-shown") || "", page);
  const scripts = await reactScripts();
  for (const script of scripts) vm.runInContext(script, page);
  return waits.at(-1);
}

test("HF-1: a frame of the skeleton was drawn: the page takes its place at once, not 300 ms later", async () => {
  const delay = await wait();
  assert.ok(delay <= 0, `React waits ${delay} ms`);
});

test("HF-2: no frame was drawn yet: the page does not wait for one", async () => {
  const delay = await wait({ drawn: false });
  assert.ok(delay <= 0, `React waits for ${delay}`);
});

test("HF-3: without the script, React keeps its 300 ms: what it reads is still where the script stands", async () => {
  assert.equal(await wait({ own: false }), 300);
});

test("HF-4: the script stands in the head of every page, whatever its language, and closes no tag", async () => {
  const [fr, en, ru] = await Promise.all(["fr", "en", "ru"].map(async (lang) => (await headScripts(lang)).get("vega-page-shown")));
  assert.ok(fr);
  assert.deepEqual([en, ru], [fr, fr]);
  assert.doesNotMatch(fr, /<\/|<!--/);
});
