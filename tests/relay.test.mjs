// Visitors whose network cuts the API's distribution. Measured on 31 December 2026 from a Moscow connection: every
// connection to CloudFront, and to five of the six addresses of Vercel tried, froze after about 16 KB; the sixth
// (76.76.21.21) served everything. The site's address is a DNS record; the API's reads and the image copies have to
// come through the site itself, for these visitors alone.
//
// Failure modes and expected outcomes:
//  RL-1 Everyone else pays for it: without the cookie the script changes nothing at all.
//  RL-2 A read goes around it: every fetch of the page, before or after its code, whatever module asks, takes the site's
//       address; an address of another host, or of the site, is left as it is.
//  RL-3 An image goes around it: written by the server's HTML, by React (setAttribute) or by a script (src).
//  RL-4 The first page is lost: the cookie comes with the first HTML, and goes once the visitor is elsewhere (a VPN).
//       Nothing is written when it is already right, on a soft navigation, or for the other countries.
//  RL-5 An open door: only the public paths of the API's distribution, not its operations.
//  RL-7 A paid answer is kept by the site's host and served to all: the distribution checks the visitor's pass at each
//       request, and its answers say « keep me » to any cache. The host keeps what it relays unless told not to
//       (vercel.com/docs/routing/rewrites, projects made since 6 April 2026): told so for every read, not for the images.
//  RL-6 The image reads answer a redirect to the distribution: it must lead back to the site.
import test from "node:test";
import assert from "node:assert/strict";
import vm from "node:vm";
import { readFile } from "node:fs/promises";
import { compile } from "./support/render-component.mjs";
import * as i18nConfig from "../dashboard/frontend/src/i18n/config.js";
import * as homePrefs from "../dashboard/frontend/src/services/home-bootstrap-preferences.js";
import * as playerMatchesPage from "../dashboard/frontend/src/services/player-matches-page.js";
import * as viewPages from "../dashboard/frontend/src/services/view-pages.js";
import * as relay from "../dashboard/frontend/src/services/relay.js";
import { API_ORIGIN } from "../dashboard/frontend/src/api-origin.js";

const { RELAY_COOKIE, relayScript } = relay;
const COPY = "/data/sources/v2/images/" + "a".repeat(64) + ".webp";

/** A page with the script run in its head: `asked` holds what the browser would fetch. */
function page(cookie) {
  const asked = [], watchers = [];
  class Element {
    constructor(nodeName, own = {}) { this.nodeName = nodeName; this.own = { ...own }; this.kids = []; }
    getAttribute(name) { return this.own[name] ?? null; }
    setAttribute(name, value) { this.own[name] = String(value); }
    querySelectorAll() { return this.kids; }
  }
  class HTMLImageElement extends Element {
    constructor(own) { super("IMG", own); }
    get src() { return this.own.src ?? ""; }
    set src(value) { this.own.src = String(value); }
  }
  const native = async (input, init) => { asked.push([input, init]); return "answer"; };
  const window = { fetch: native };
  const context = {
    window, Element, HTMLImageElement, URL,
    document: { cookie },
    addEventListener() {},
    MutationObserver: class { constructor(act) { this.act = act; } observe() { watchers.push(this.act); } disconnect() {} },
  };
  vm.runInNewContext(relayScript, context);
  return { asked, window, native, watchers, Element, HTMLImageElement, read: (...nodes) => watchers.forEach((act) => act([{ addedNodes: nodes }])) };
}

test("RL-1 without the cookie nothing is touched", () => {
  for (const cookie of ["", "vega.lang=ru", `${RELAY_COOKIE}=0`, `x${RELAY_COOKIE}=1`]) {
    const p = page(cookie);
    assert.equal(p.window.fetch, p.native, cookie);
    assert.equal(p.watchers.length, 0);
    const image = new p.HTMLImageElement();
    image.src = API_ORIGIN + COPY;
    assert.equal(image.src, API_ORIGIN + COPY);
    assert.equal(Object.hasOwn(p.HTMLImageElement.prototype, "setAttribute"), false);
  }
});

test("RL-2 every read of the API takes the site's address", async () => {
  const p = page(`vega.lang=ru; ${RELAY_COOKIE}=1`), init = { headers: { Accept: "application/json" } };
  assert.equal(await p.window.fetch(`${API_ORIGIN}/api/fixtures?season=2026/2027`, init), "answer");
  await p.window.fetch(new URL(`${API_ORIGIN}/live/scores`));
  for (const other of ["/api/account/me", "https://tiles.openfreemap.org/x", `${API_ORIGIN}.example/api/x`]) await p.window.fetch(other);
  const request = { url: "a request already made" };
  await p.window.fetch(request);
  assert.deepEqual(p.asked, [
    ["/relay/api/fixtures?season=2026/2027", init], ["/relay/live/scores", undefined],
    ["/api/account/me", undefined], ["https://tiles.openfreemap.org/x", undefined], [`${API_ORIGIN}.example/api/x`, undefined],
    [request, undefined],
  ]);
});

test("RL-3 every image copy takes the site's address", () => {
  const p = page(`${RELAY_COOKIE}=1`);
  const drawn = new p.HTMLImageElement();
  drawn.setAttribute("src", API_ORIGIN + COPY);
  drawn.setAttribute("alt", API_ORIGIN + COPY);
  assert.deepEqual(drawn.own, { src: "/relay" + COPY, alt: API_ORIGIN + COPY });
  const written = new p.HTMLImageElement();
  written.src = API_ORIGIN + COPY;
  assert.equal(written.src, "/relay" + COPY);
  // The server's HTML: alone, inside what arrives with it, and the file asked for ahead.
  const alone = new p.HTMLImageElement({ src: API_ORIGIN + COPY }), inside = new p.HTMLImageElement({ src: API_ORIGIN + COPY });
  const own = new p.HTMLImageElement({ src: "/branding/agonetic/symbol-dark.svg" }), empty = new p.HTMLImageElement();
  const box = new p.Element("DIV"), ahead = new p.Element("LINK", { rel: "preload", href: API_ORIGIN + COPY }), text = { nodeName: "#text" };
  box.kids.push(inside);
  p.read(alone, box, own, empty, ahead, text);
  assert.deepEqual([alone.src, inside.src, own.src, empty.own, ahead.own.href], ["/relay" + COPY, "/relay" + COPY, "/branding/agonetic/symbol-dark.svg", {}, "/relay" + COPY]);
});

async function loadProxy() {
  const response = (extra) => { const set = []; return { ...extra, cookiesSet: set, cookies: { set: (name, value, options) => set.push({ name, value, options }) } }; };
  const { proxy, config } = await compile("../proxy.js", {
    "next/server": { NextResponse: { redirect: () => response({}), rewrite: () => response({}) } },
    "./src/i18n/config.js": i18nConfig,
    "./src/services/home-bootstrap-preferences.js": homePrefs,
    "./src/services/player-matches-page.js": playerMatchesPage,
    "./src/services/view-pages.js": viewPages,
    "./src/services/relay.js": relay,
  });
  const visit = (country, { cookie, rsc, path = "/" } = {}) => {
    const nextUrl = new URL("https://app.agonetic.com" + path);
    const headers = new Headers({ "x-vercel-id": "arn1::x", ...(country ? { "x-vercel-ip-country": country } : {}), ...(rsc ? { rsc: "1" } : {}) });
    const cookies = { "vega.lang": "ru", ...(cookie ? { [RELAY_COOKIE]: cookie } : {}) };
    return proxy({ url: nextUrl.href, nextUrl, headers, cookies: { get: (name) => (cookies[name] ? { value: cookies[name] } : undefined) } })
      .cookiesSet.filter(({ name }) => name === RELAY_COOKIE);
  };
  return { visit, config };
}

test("RL-4 the cookie comes with the first page and goes with the country", async () => {
  const { visit } = await loadProxy();
  for (const path of ["/", "/matchs?id=m_abc123", "/confidentialite"]) {
    const [set, ...more] = visit("RU", { path });
    assert.deepEqual([set.value, set.options.path, set.options.maxAge, more.length], ["1", "/", undefined, 0]);
  }
  assert.equal(visit("ru").length, 1);
  assert.deepEqual(visit("RU", { cookie: "1" }), []);
  assert.deepEqual(visit("RU", { rsc: true }), []);
  for (const country of ["FR", "KZ", "US", null]) {
    assert.deepEqual(visit(country), [], country);
    const [gone] = visit(country, { cookie: "1" });
    assert.deepEqual([gone.value, gone.options.maxAge], ["", 0]);
  }
});

test("RL-5 the relay serves the public paths of the distribution alone, and the proxy leaves it alone", async () => {
  const { default: next } = await import("../dashboard/frontend/next.config.mjs");
  const rules = await next.rewrites();
  assert.deepEqual(rules.map(({ source }) => source), ["/relay/:kind(data|live)/:path*", "/relay/api/:path((?!ops(?:/|$)).*)"]);
  for (const { destination } of rules) assert.equal(new URL(destination.replaceAll("/:", "/")).origin, API_ORIGIN);
  const { config } = await loadProxy();
  const matcher = new RegExp(`^${config.matcher[0]}$`);
  assert.deepEqual(["/relay/api/fixtures", "/relay/data/x.webp", "/matchs"].map((path) => matcher.test(path)), [false, false, true]);
});

test("RL-7 the host keeps no answer of the API, whose paid ones are checked by the distribution", async () => {
  const { default: next } = await import("../dashboard/frontend/next.config.mjs");
  const rule = (await next.headers()).filter(({ headers }) => headers.some(({ key }) => key === "x-vercel-enable-rewrite-caching"));
  assert.deepEqual(rule, [{ source: "/relay/:kind(api|live)/:path*", headers: [{ key: "x-vercel-enable-rewrite-caching", value: "0" }] }]);
});

test("RL-6 an image read answers the copy's address on the site", async () => {
  const { GET } = await import("../dashboard/frontend/app/relay/api/assets/route.js");
  const real = globalThis.fetch, asked = [];
  const answer = async (upstream) => {
    globalThis.fetch = async (url, options) => { asked.push([url, options.redirect]); return upstream; };
    try { return await GET(new Request("https://app.agonetic.com/relay/api/assets?url=https%3A%2F%2Fcdn.example%2Fa.png")); } finally { globalThis.fetch = real; }
  };
  const found = await answer(new Response(null, { status: 302, headers: { Location: API_ORIGIN + COPY, "Cache-Control": "public, max-age=60" } }));
  assert.deepEqual([found.status, found.headers.get("location"), found.headers.get("cache-control")], [302, "/relay" + COPY, "public, max-age=60"]);
  assert.deepEqual(asked[0], [`${API_ORIGIN}/api/assets?url=https%3A%2F%2Fcdn.example%2Fa.png`, "manual"]);
  const missing = await answer(Response.json({ error: {} }, { status: 404, headers: { "Cache-Control": "public, max-age=0" } }));
  assert.deepEqual([missing.status, missing.headers.get("location")], [404, null]);
  // Never a redirect to somewhere else.
  assert.equal((await answer(new Response(null, { status: 302, headers: { Location: "https://evil.example/x.png" } }))).status, 404);
  globalThis.fetch = async () => { throw new Error("cut"); };
  try { assert.equal((await GET(new Request("https://app.agonetic.com/relay/api/assets?url=x"))).status, 502); } finally { globalThis.fetch = real; }
});

test("the script stands in the head of every page, before what reads or draws", async () => {
  const layout = await readFile(new URL("../dashboard/frontend/app/(locale)/loc/[lang]/layout.jsx", import.meta.url), "utf8");
  const at = layout.indexOf('id="vega-relay"');
  assert.ok(at > layout.indexOf("<head>") && at < layout.indexOf('rel="preconnect"'));
});
