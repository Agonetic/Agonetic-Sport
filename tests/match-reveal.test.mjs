// docs/audits/2026-12-27/FAILURE_MODES_MATCH_REVEAL.md, MR-1 to MR-12, on real React: a match or a tab whose code is there
// is drawn at once. React keeps a skeleton it has shown for 300 ms, and they waited behind it.
import test from "node:test";
import assert from "node:assert/strict";
import { setTimeout as wait } from "node:timers/promises";
import { drawn, slowList } from "./support/react-draw.mjs";
import { compile, React, requireLocal, src } from "./support/render-component.mjs";

const h = React.createElement;
const { codeOf, part } = await src("services/part-code.js");
const { default: Apart } = await compile("components/Apart.jsx", {});

/** A match opened by a tap: its figures come after 40 ms, its code after `code`. When each thing is on screen. */
async function opened(t, code, ahead) {
  const at = { skeletons: 0, detail: [] };
  const Detail = () => {
    React.useEffect(() => { at.detail.push(performance.now()); }, []);
    return h("p");
  };
  const Skeleton = () => { React.useEffect(() => { at.skeletons++; }, []); return h("i"); };
  let value = null, told;
  const inner = ({ children }) => children;
  const loadMatchDetail = codeOf(async () => { await code(); return { __esModule: true, default: Detail }; });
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
  // The tap starts the real render, after compiling the fixture and creating the browser.
  const { errors, page } = drawn(t, null);
  const tapped = performance.now();
  page.render(h(Page));
  await wait(40);
  await t.waitFor(() => assert.ok(told, "the page subscribed to the figures"), { interval: 5 });
  value = { id: "m_aaaaaa" };
  const figures = performance.now();
  told();
  return { at, errors, tapped, figures };
}

test("MR-1: code already there: the match is drawn with its figures, not 300 ms after its skeleton", async (t) => {
  const { at, figures } = await opened(t, async () => {});
  await wait(500);
  assert.equal(at.detail.length, 1);
  assert.ok(at.detail[0] - figures < 200, `drawn ${Math.round(at.detail[0] - figures)} ms after its figures`);
});

test("MR-2: code that comes after the figures: drawn when it comes, once", async (t) => {
  const { at, tapped } = await opened(t, () => wait(120));
  await wait(600);
  assert.equal(at.detail.length, 1);
  const elapsed = at.detail[0] - tapped;
  assert.ok(elapsed < 280, `drawn ${Math.round(elapsed)} ms after the tap, its code there at 120 ms`);
});

test("MR-3: code that never comes: the page's error, as before, and nothing drawn", async (t) => {
  const { at, errors } = await opened(t, async () => { throw new Error("lost"); });
  await wait(500);
  assert.equal(at.detail.length, 0);
  assert.deepEqual(errors.map((error) => error.message), ["lost"]);
});

test("MR-4: code read ahead: the match comes without a second skeleton", async (t) => {
  const { at, figures } = await opened(t, async () => {}, true);
  await wait(100);
  assert.equal(at.detail.length, 1);
  assert.ok(at.detail[0] - figures < 60, `drawn ${Math.round(at.detail[0] - figures)} ms after its figures`);
  assert.equal(at.skeletons, 1, "the skeleton of the figures only");
});

/** Measure the effect that marks a tab on screen, independently of when the test gets to inspect it. */
async function tabs(t, load = () => wait(60)) {
  const at = {};
  const tab = (name) => () => {
    React.useEffect(() => { (at[name] ||= []).push(performance.now()); }, []);
    return h("p", null, name);
  };
  const near = codeOf(async () => ({ default: tab("near") })), far = codeOf(async () => (await load(), { default: tab("far") }));
  const CODE = { near, far }, Near = part(near), Far = part(far);
  let open;
  const Page = () => {
    const [view, set] = React.useState("table");
    React.useEffect(() => { open = set; }, []);
    return h(Apart, { code: CODE[view], fallback: h("i") }, view === "table" && h("b"), view === "near" && h(Near), view === "far" && h(Far));
  };
  drawn(t, h(Page));
  await t.waitFor(() => assert.ok(open, "the table mounted"));
  async function show(name) {
    const visit = at[name]?.length ?? 0, tapped = performance.now();
    open(name);
    await t.waitFor(() => assert.ok(at[name]?.[visit] != null, `${name} visit ${visit + 1} mounted`));
    return at[name][visit] - tapped;
  }
  return { at, open, show, far };
}

test("MR-5: a tab whose code comes 60 ms after the tap is drawn then, and at once the next time", async (t) => {
  const { at, show } = await tabs(t);
  const first = await show("far");
  await wait(450);
  assert.equal(at.far.length, 1);
  assert.ok(first < 200, `drawn ${Math.round(first)} ms after the tap`);
  await show("near");
  const again = await show("far");
  assert.equal(at.far.length, 2);
  assert.ok(again < 45, `drawn ${Math.round(again)} ms after the second tap`);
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

test("MR-8: a part long to draw leaves room for a tap", { timeout: 5000 }, async (t) => {
  const { Long, check } = slowList(t);
  const code = codeOf(async () => (await wait(60), { default: Long }));
  drawn(t, apart(code, h(part(code))));
  await check();
});

test("MR-9: another tab opened while the code is on its way: only that one is drawn, once", async (t) => {
  const pending = Promise.withResolvers();
  const { at, open, show, far } = await tabs(t, () => pending.promise);
  open("far");
  await t.waitFor(() => assert.ok(far.asked, "the first tab asked for its code"));
  await show("near");
  pending.resolve();
  await far.asked;
  await wait(450);
  assert.equal(at.near.length, 1);
  assert.equal(at.far, undefined);
  const elapsed = await show("far");
  assert.equal(at.far.length, 1);
  assert.ok(elapsed < 60, `drawn ${Math.round(elapsed)} ms after reopening`);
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
  let asked = 0, mounted;
  const Part = () => {
    React.useEffect(() => { mounted = performance.now(); }, []);
    return h("p");
  };
  const code = codeOf(async () => { if (!asked++) throw new Error("lost"); await wait(40); return { default: Part }; });
  await assert.rejects(code());
  const { errors, page } = drawn(t, null);
  const tapped = performance.now();
  page.render(apart(code, h(part(code))));
  await t.waitFor(() => assert.ok(mounted, "the retry mounted"));
  assert.equal(asked, 2);
  assert.ok(mounted - tapped < 150, `drawn ${Math.round(mounted - tapped)} ms after retrying`);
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
  const { renderToString } = requireLocal("react-dom/server");
  assert.match(renderToString(h(Apart, { code, fallback: h("i") }, h(part(code)))), /<p>part<\/p>/);
});
