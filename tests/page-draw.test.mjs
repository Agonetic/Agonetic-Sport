// docs/audits/2026-12-27/FAILURE_MODES_PAGE_DRAW.md, PD-1 to PD-11, on real React: a page opened from another is drawn when
// its code is there. React keeps a skeleton it has shown for 300 ms, and the page waited behind it.
import test from "node:test";
import assert from "node:assert/strict";
import { setTimeout as wait } from "node:timers/promises";
import { drawn, slowList } from "./support/react-draw.mjs";
import { compile, React } from "./support/render-component.mjs";

const h = React.createElement;
const { default: PageDraw, usePageThere, usePageWait } = await compile("components/PageDraw.jsx", {});

/** The router: the page of `route` behind the skeleton, its code there after `ms`. `at`: when each thing came on screen. */
function site(at, start = performance.now()) {
  const now = () => performance.now() - start, pages = new Map();
  const pageOf = (name, ms, Body = () => h("p")) => {
    if (!pages.has(name))
      pages.set(name, React.lazy(() => wait(ms).then(() => ({ default: () => {
        if (name !== "bare") usePageThere();
        React.useEffect(() => {
          (at[name] ||= []).push(now());
          at.mounted.resolve(name);
        }, []);
        return h(Body);
      } }))));
    return pages.get(name);
  };
  const Loading = () => { usePageWait(); React.useEffect(() => { at.skeletons.push(now()); }, []); return h("i"); };
  const Router = ({ route: [name, ms, Body] }) => { at.tries++; return h(React.Suspense, { key: name, fallback: h(Loading) }, h(pageOf(name, ms, Body))); };
  return (...route) => h(PageDraw, null, h(Router, { route }));
}
const seen = () => ({ skeletons: [], tries: 0, mounted: Promise.withResolvers() });

test("PD-2: a page that takes longer than 300 ms is not asked for: drawn by React, as before", { timeout: 5000 }, async (t) => {
  const at = seen();
  drawn(t, site(at)("a", 400));
  assert.equal(await at.mounted.promise, "a");
  assert.equal(at.a.length, 1);
  assert.equal(at.tries, 1);
  assert.equal(at.skeletons.length, 1);
});

test("PD-3: a page long to draw leaves room for a tap, and is begun again once at most", { timeout: 5000 }, async (t) => {
  const { Long, check } = slowList(t);
  drawn(t, site(seen())("a", 60, Long));
  const rows = await check();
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

test("PD-1, PD-5: an early page is drawn once and keeps its state and effects", async (t) => {
  const at = seen(), to = site(at);
  let draws = 0;
  const { page } = drawn(t, to("a", 100, () => { draws++; return h("p"); }));
  await wait(250);
  assert.equal(at.a.length, 1);
  assert.ok(at.a[0] < 220, "drawn after " + Math.round(at.a[0]) + " ms");
  assert.equal(at.tries, 2, "the skeleton, then the page");
  const before = draws;
  await wait(200);
  assert.equal(draws, before);
  page.render(to("a", 100));
  await wait(60);
  assert.equal(at.a.length, 1);
});

test("PD-6: a page that fails shows the site's error, once", { timeout: 5000 }, async (t) => {
  const at = seen(), caught = Promise.withResolvers(), said = [];
  class Safe extends React.Component {
    static getDerivedStateFromError(error) { return { error }; }
    componentDidCatch(error) { said.push(error.message); caught.resolve(); }
    render() { return this.state?.error ? h("em") : this.props.children; }
  }
  const router = site(at)("a", 60, () => { throw new Error("broken"); });
  t.mock.method(console, "error", () => {});
  drawn(t, h(PageDraw, null, h(Safe, null, router.props.children)));
  await caught.promise;
  // Watch for a second report after React has committed the first one.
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

test("PD-10: a page that still misses something once it is prepared is asked for once, then left to React", { timeout: 5000 }, async (t) => {
  const at = seen(), Late = React.lazy(() => wait(200).then(() => ({ default: () => h("b") })));
  drawn(t, site(at)("a", 60, () => h(Late)));
  assert.equal(await at.mounted.promise, "a");
  assert.equal(at.a.length, 1);
  assert.equal(at.tries, 2);
});

test("PD-11: a page without the frame that says it (terms, sign-in) is drawn by React, as before", { timeout: 5000 }, async (t) => {
  const at = seen();
  drawn(t, site(at)("bare", 60));
  assert.equal(await at.mounted.promise, "bare");
  assert.equal(at.bare.length, 1);
  assert.equal(at.tries, 1);
});
