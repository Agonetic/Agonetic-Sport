// docs/audits/2026-12-27/FAILURE_MODES_PAGE_DRAW.md, PD-1 to PD-11, on real React: a page opened from another is drawn when
// its code is there. React keeps a skeleton it has shown for 300 ms, and the page waited behind it.
import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { compile, React, root } from "./support/render-component.mjs";

process.env.NODE_ENV = "development";
const { createRoot } = createRequire(`${root}/dashboard/package.json`)("react-dom/client");
const h = React.createElement;
const { default: PageDraw, usePageThere, usePageWait } = await compile("components/PageDraw.jsx", {});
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

/** The router: the page of `route` behind the skeleton, its code there after `ms`. `at`: when each thing came on screen. */
function site(at, start = performance.now()) {
  const now = () => performance.now() - start, pages = new Map();
  const pageOf = (name, ms, Body = () => h("p")) => {
    if (!pages.has(name))
      pages.set(name, React.lazy(() => wait(ms).then(() => ({ default: () => {
        if (name !== "bare") usePageThere();
        React.useEffect(() => { (at[name] ||= []).push(now()); }, []);
        return h(Body);
      } }))));
    return pages.get(name);
  };
  const Loading = () => { usePageWait(); React.useEffect(() => { at.skeletons.push(now()); }, []); return h("i"); };
  const Router = ({ route: [name, ms, Body] }) => { at.tries++; return h(React.Suspense, { key: name, fallback: h(Loading) }, h(pageOf(name, ms, Body))); };
  return (...route) => h(PageDraw, null, h(Router, { route }));
}
const seen = () => ({ skeletons: [], tries: 0 });

test("PD-1: a page whose code comes 100 ms after its skeleton is drawn then, once", async (t) => {
  const at = seen();
  drawn(t, site(at)("a", 100));
  await wait(450);
  assert.equal(at.a.length, 1);
  assert.ok(at.a[0] < 220, `drawn after ${Math.round(at.a[0])} ms`);
  assert.equal(at.tries, 2, "the skeleton, then the page: the router is asked once");
});

test("PD-2: a page that takes longer than 300 ms is not asked for: drawn by React, as before", async (t) => {
  const at = seen();
  drawn(t, site(at)("a", 400));
  await wait(550);
  assert.equal(at.a.length, 1);
  assert.equal(at.tries, 1);
  assert.equal(at.skeletons.length, 1);
});

const busy = (ms) => { for (const end = performance.now() + ms; performance.now() < end; ); };

test("PD-3: a page long to draw leaves room for a tap, and is begun again once at most", async (t) => {
  const at = seen();
  let rows = 0;
  const Row = () => (rows++, busy(6), h("b"));
  const Long = () => h("p", null, Array.from({ length: 30 }, (_, i) => h(Row, { key: i })));
  drawn(t, site(at)("a", 60, Long));
  let last = performance.now(), longest = 0;
  while (!at.a) {
    await new Promise((turn) => setImmediate(turn));
    longest = Math.max(longest, performance.now() - last);
    last = performance.now();
  }
  assert.ok(longest < 90, `nothing else ran for ${Math.round(longest)} ms of the 180 it takes`);
  assert.ok(rows <= 40, `${rows} rows drawn for the 30 of the page`);
});

test("PD-4: another page opened during the skeleton: that one is drawn, once, and the first never", async (t) => {
  const at = seen(), to = site(at);
  const { errors, page } = drawn(t, to("a", 120));
  await wait(60);
  page.render(to("b", 90));
  await wait(500);
  assert.equal(at.b.length, 1);
  assert.ok(at.b[0] < 300, `drawn after ${Math.round(at.b[0])} ms`);
  assert.equal(at.a, undefined);
  assert.deepEqual(errors, []);
});

test("PD-5: an open page, its state and its effects are left alone", async (t) => {
  const at = seen(), to = site(at);
  let draws = 0;
  const { page } = drawn(t, to("a", 60, () => { draws++; return h("p"); }));
  await wait(200);
  assert.equal(at.a.length, 1);
  const before = draws;
  await wait(200);
  assert.equal(draws, before);
  page.render(to("a", 60));
  await wait(60);
  assert.equal(at.a.length, 1);
});

test("PD-6: a page that fails shows the site's error, once", async (t) => {
  const at = seen();
  class Safe extends React.Component {
    static getDerivedStateFromError(error) { return { error }; }
    componentDidCatch(error) { (this.props.said).push(error.message); }
    render() { return this.state?.error ? h("em") : this.props.children; }
  }
  const said = [], router = site(at)("a", 60, () => { throw new Error("broken"); });
  t.mock.method(console, "error", () => {});
  drawn(t, h(PageDraw, null, h(Safe, { said }, router.props.children)));
  await wait(450);
  assert.deepEqual(said, ["broken"]);
});

test("PD-7: pages that are not one element (a list, a text, nothing) are drawn as they came", async (t) => {
  const Loading = () => { usePageWait(); return h("i"); };
  const { errors, page } = drawn(t, h(PageDraw, null, null));
  for (const children of ["text", [h("p", { key: 1 }), h(Loading, { key: 2 })]]) {
    page.render(h(PageDraw, null, children));
    await wait(80);
  }
  assert.deepEqual(errors, []);
});

test("PD-8: a skeleton outside of the pages (the site's first load) asks for nothing", async (t) => {
  const Loading = () => { usePageWait(); return h("i"); };
  const Page = () => { usePageThere(); return h("p"); };
  const { errors } = drawn(t, [h(Loading, { key: 1 }), h(Page, { key: 2 })]);
  await wait(50);
  assert.deepEqual(errors, []);
});

test("PD-9: the skeleton left before its page came: nothing goes on", async (t) => {
  const at = seen();
  const { errors, page } = drawn(t, site(at)("a", 200));
  await wait(50);
  page.render(h("b"));
  await wait(300);
  assert.equal(at.tries, 1);
  assert.equal(at.a, undefined);
  assert.deepEqual(errors, []);
});

test("PD-10: a page that still misses something once it is prepared is asked for once, then left to React", async (t) => {
  const at = seen(), Late = React.lazy(() => wait(200).then(() => ({ default: () => h("b") })));
  drawn(t, site(at)("a", 60, () => h(Late)));
  await wait(700);
  assert.equal(at.a.length, 1);
  assert.equal(at.tries, 2);
});

test("PD-11: a page without the frame that says it (terms, sign-in) is drawn by React, as before", async (t) => {
  const at = seen();
  drawn(t, site(at)("bare", 60));
  await wait(500);
  assert.equal(at.bare.length, 1);
  assert.equal(at.tries, 1);
});
