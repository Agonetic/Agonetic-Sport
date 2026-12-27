// docs/audits/2026-12-27/FAILURE_MODES_MATCH_REVEAL.md, MR-1 to MR-12, on real React: a match or a tab whose code is there
// is drawn at once. React keeps a skeleton it has shown for 300 ms, and they waited behind it.
import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { compile, React, root, src } from "./support/render-component.mjs";

process.env.NODE_ENV = "development";
const { createRoot } = createRequire(`${root}/dashboard/package.json`)("react-dom/client");
const h = React.createElement;
const { codeOf, part } = await src("services/part-code.js");
const { default: Apart } = await compile("components/Apart.jsx", {});
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** The little of a browser that React needs to draw. */
function browser() {
  const deaf = { addEventListener() {}, removeEventListener() {} };
  const doc = { ...deaf, nodeType: 9, activeElement: null };
  const element = (name) => ({
    ...deaf, nodeType: 1, nodeName: name, tagName: name, ownerDocument: doc, namespaceURI: "http://www.w3.org/1999/xhtml",
    style: { setProperty() {} }, setAttribute() {}, removeAttribute() {}, appendChild() {}, insertBefore() {}, removeChild() {},
    getRootNode: () => doc,
  });
  doc.createElement = element;
  doc.createTextNode = () => ({ ...element("#text"), nodeType: 3 });
  doc.documentElement = element("HTML");
  doc.body = element("BODY");
  const view = { ...deaf, document: doc, HTMLIFrameElement: class {}, location: new URL("https://site.test/") };
  doc.defaultView = view;
  Object.assign(globalThis, { window: view, document: doc });
  return element("DIV");
}

/** Draws `element` in that browser, taken down after the test. */
function drawn(t, element) {
  const kept = ["window", "document"].map((name) => [name, Object.getOwnPropertyDescriptor(globalThis, name)]);
  const errors = [], page = createRoot(browser(), { onUncaughtError: (error) => errors.push(error) });
  t.after(async () => {
    page.unmount();
    await wait(20);
    for (const [name, own] of kept) own ? Object.defineProperty(globalThis, name, own) : delete globalThis[name];
  });
  page.render(element);
  return { errors, page };
}

/** A match opened by a tap: its figures come after 40 ms, its code after `code`. When each thing is on screen. */
async function opened(t, code, ahead) {
  const at = { skeleton: [], detail: [], mounts: 0, asked: 0 }, start = performance.now(), now = () => performance.now() - start;
  const Detail = () => {
    React.useEffect(() => { at.mounts++; at.detail.push(now()); }, []);
    return h("p");
  };
  const Skeleton = () => { React.useEffect(() => { at.skeleton.push(now()); }, []); return h("i"); };
  let value = null, told = () => {};
  const inner = ({ children }) => children;
  const loadMatchDetail = codeOf(async () => { at.asked++; await code(); return { __esModule: true, default: Detail }; });
  if (ahead) await loadMatchDetail();
  const { default: Page } = await compile("views/MatchesPage.jsx", {
    "next/navigation": { useSearchParams: () => new URLSearchParams({ id: "m_aaaaaa" }) },
    "../hooks/useStaticRender.js": { useStaticQuery: (query) => query },
    "../components/Layout.jsx": { __esModule: true, default: inner },
    "../hooks/FootballContext.jsx": { useFootball: () => ({ filters: {}, client: {} }) },
    "../components/UI.jsx": { AsyncState: ({ resource, loading, children }) => (resource.value ? children(resource.value) : loading) },
    "../services/page-code.js": { loadMatchDetail },
    "../components/Apart.jsx": { __esModule: true, default: Apart },
    "../components/MatchSkeleton.jsx": { __esModule: true, default: Skeleton },
    "../services/resources.js": {
      useResource: () => ({ value: React.useSyncExternalStore((f) => ((told = f), () => {}), () => value), loading: !value }),
      primeResource: async () => {}, json: async () => {},
    },
    "../services/match-nav.js": { loadMatchNav() {} },
    "../services/remote-match.js": { loadRemoteMatch() {} },
    "../services/match-resources.js": { matchResourceKey: () => "k", validateMatchPublication() {} },
    "../services/preference-effects.js": { matchesLeague: () => null },
    "../hooks/usePreselect.js": { __esModule: true, default: () => {} },
    "../components/CalendarPage.jsx": { __esModule: true, default: () => null },
    "../components/CalendarSkeleton.jsx": { __esModule: true, default: () => null },
    "../components/WorldCupArchiveMatch.jsx": { __esModule: true, default: () => null },
  });
  const { errors } = drawn(t, h(Page));
  await wait(40);
  value = { id: "m_aaaaaa" };
  told();
  return { at, errors, figures: now() };
}

test("MR-1: code already there: the match is drawn with its figures, not 300 ms after its skeleton", async (t) => {
  const { at, figures } = await opened(t, async () => {});
  await wait(500);
  assert.equal(at.mounts, 1);
  assert.ok(at.detail[0] - figures < 200, `drawn ${Math.round(at.detail[0] - figures)} ms after its figures`);
});

test("MR-2: code that comes after the figures: drawn when it comes, once", async (t) => {
  const { at } = await opened(t, () => wait(120));
  await wait(600);
  assert.equal(at.mounts, 1);
  assert.ok(at.detail[0] < 280, `drawn ${Math.round(at.detail[0])} ms after the tap, its code there at 120 ms`);
});

test("MR-3: code that never comes: the page's error, as before, and nothing drawn", async (t) => {
  const { at, errors } = await opened(t, async () => { throw new Error("lost"); });
  await wait(500);
  assert.equal(at.mounts, 0);
  assert.deepEqual(errors.map((error) => error.message), ["lost"]);
});

test("MR-4: code read ahead: the match comes without a second skeleton", async (t) => {
  const { at, figures } = await opened(t, async () => {}, true);
  await wait(100);
  assert.equal(at.mounts, 1);
  assert.ok(at.detail[0] - figures < 60, `drawn ${Math.round(at.detail[0] - figures)} ms after its figures`);
  assert.equal(at.skeleton.length, 1, "the skeleton of the figures only");
});

/** Three tabs in one boundary; `far` takes 60 ms to come. `at`: when each is on screen, `kept`: what a second visit finds. */
async function tabs(t) {
  const at = {}, start = performance.now();
  const tab = (name) => () => {
    const [mine] = React.useState(() => ({}));
    React.useEffect(() => { (at[name] ||= []).push({ ms: performance.now() - start, mine }); }, []);
    return h("p", null, name);
  };
  const near = codeOf(async () => ({ default: tab("near") })), far = codeOf(async () => (await wait(60), { default: tab("far") }));
  const CODE = { near, far }, Near = part(near), Far = part(far);
  let open;
  const Page = () => {
    const [view, set] = React.useState("table");
    open = set;
    return h(Apart, { code: CODE[view], fallback: h("i") }, view === "table" && h("b"), view === "near" && h(Near), view === "far" && h(Far));
  };
  drawn(t, h(Page));
  await wait(30);
  return { at, open, now: () => performance.now() - start };
}

test("MR-5: a tab whose code comes 60 ms after the tap is drawn then, and at once the next time", async (t) => {
  const { at, open, now } = await tabs(t);
  let tapped = now();
  open("far");
  await wait(450);
  assert.equal(at.far.length, 1);
  assert.ok(at.far[0].ms - tapped < 200, `drawn ${Math.round(at.far[0].ms - tapped)} ms after the tap`);
  open("near");
  await wait(50);
  tapped = now();
  open("far");
  await wait(50);
  assert.ok(at.far[1].ms - tapped < 45);
});

/** A part of `code` in its boundary, in a page of its own. */
const apart = (code, children) => h(Apart, { code, fallback: h("i") }, children);

test("MR-6: a locked part is not mounted: its code is not asked for, whatever else its boundary waits for", async (t) => {
  let asked = 0;
  const code = codeOf(async () => (asked++, { default: () => h("p") })), Other = React.lazy(() => wait(40).then(() => ({ default: () => h("b") })));
  const { page } = drawn(t, apart(code, h("b")));
  await wait(40);
  page.render(apart(code, h(Other)));
  await wait(120);
  assert.equal(asked, 0);
});

test("MR-7: a part that asks for a stylesheet comes with it, or after 300 ms at most", async (t) => {
  const before = Object.getOwnPropertyDescriptor(globalThis, "document"), links = new Map();
  t.after(() => (before ? Object.defineProperty(globalThis, "document", before) : delete globalThis.document));
  globalThis.document = { querySelector: (wanted) => [...links].find(([href]) => wanted.includes(`"${href}"`))?.[1] };
  const link = (href) => Object.assign(new EventTarget(), { href: `https://site.test${href}` });
  const preload = (href) => { if (href !== "/there.css" && !links.has(href)) links.set(href, link(href)); };
  const { codeOf: styledCode } = await compile("services/part-code.js", { "react-dom": { preload } });
  const time = async (href, then) => {
    const start = performance.now(), code = styledCode(async () => "part", href)();
    then?.();
    assert.equal(await code, "part");
    return performance.now() - start;
  };
  const come = (type) => () => setTimeout(() => links.get("/a.css").dispatchEvent(new Event(type)), 60);
  const first = await time("/a.css", come("load"));
  assert.ok(first >= 55 && first < 200, `${Math.round(first)} ms`);
  assert.ok((await time("/a.css")) < 30, "a second part of the same stylesheet does not wait");
  assert.ok((await time("/there.css")) < 30, "nor one whose page came with it");
  links.set("/read.css", link("/read.css"));
  t.mock.method(performance, "getEntriesByName", (name) => (name.endsWith("/read.css") ? [{}] : []));
  assert.ok((await time("/read.css")) < 30, "nor one that was read before: it will not say so again");
  const lost = time("/lost.css", () => links.get("/lost.css").dispatchEvent(new Event("error")));
  assert.ok((await lost) < 30, "nor one that is refused");
  const late = await time("/late.css");
  assert.ok(late >= 290 && late < 450, `${Math.round(late)} ms`);
});

test("MR-8: a part long to draw leaves room for a tap", async (t) => {
  const busy = (ms) => { for (const end = performance.now() + ms; performance.now() < end; ); };
  const Row = () => (busy(6), h("b"));
  let there = 0;
  const Long = () => { React.useEffect(() => { there = performance.now(); }, []); return h("p", null, Array.from({ length: 30 }, (_, i) => h(Row, { key: i }))); };
  const code = codeOf(async () => (await wait(60), { default: Long }));
  drawn(t, apart(code, h(part(code))));
  let last = performance.now(), longest = 0;
  while (!there) {
    await new Promise((turn) => setImmediate(turn));
    longest = Math.max(longest, performance.now() - last);
    last = performance.now();
  }
  assert.ok(longest < 90, `nothing else ran for ${Math.round(longest)} ms of the 180 it takes`);
});

test("MR-9: another tab opened while the code is on its way: only that one is drawn, once", async (t) => {
  const { at, open } = await tabs(t);
  open("far");
  await wait(20);
  open("near");
  await wait(450);
  assert.equal(at.near.length, 1);
  assert.equal(at.far, undefined);
  open("far");
  await wait(60);
  assert.equal(at.far.length, 1);
});

test("MR-10: a page left while the code is on its way: nothing is drawn, nothing fails", async (t) => {
  let draws = 0;
  const code = codeOf(async () => (await wait(40), { default: () => (draws++, h("p")) }));
  const { errors, page } = drawn(t, apart(code, h(part(code))));
  await wait(10);
  page.render(h("b"));
  await wait(120);
  assert.equal(draws, 0);
  assert.deepEqual(errors, []);
});

test("MR-11: code lost while read ahead is asked for again by the part, and drawn", async (t) => {
  let asked = 0, draws = 0;
  const code = codeOf(async () => { if (!asked++) throw new Error("lost"); await wait(40); return { default: () => (draws++, h("p")) }; });
  await assert.rejects(code());
  const { errors } = drawn(t, apart(code, h(part(code))));
  await wait(150);
  assert.ok(draws > 0);
  assert.deepEqual(errors, []);
});

test("MR-12: in Strict Mode, and on the server, a part whose code is there is drawn without its skeleton", async (t) => {
  const code = codeOf(async () => ({ default: () => h("p", null, "part") }));
  await code();
  let skeletons = 0;
  const Skeleton = () => (skeletons++, h("i"));
  const page = h(React.StrictMode, null, h(Apart, { code, fallback: h(Skeleton) }, h(part(code))));
  const { errors } = drawn(t, page);
  await wait(60);
  assert.equal(skeletons, 0);
  assert.deepEqual(errors, []);
  const { renderToString } = createRequire(`${root}/dashboard/package.json`)("react-dom/server");
  assert.match(renderToString(h(Apart, { code, fallback: h("i") }, h(part(code)))), /<p>part<\/p>/);
});
