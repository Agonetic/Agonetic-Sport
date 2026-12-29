import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { setImmediate as nextTurn, setTimeout as wait } from "node:timers/promises";
import { React, root } from "./render-component.mjs";

process.env.NODE_ENV = "development";
const { createRoot } = createRequire(`${root}/dashboard/package.json`)("react-dom/client");
const h = React.createElement;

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
export function drawn(t, element) {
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

/** A slow phone spends 6 ms per row. Advance React's clock by that cost without spinning.
 * A queued tap must run before half the list draws. Count work on this thread, excluding
 * time the machine gave to another test or the site build. */
export function slowList(t) {
  const msPerRow = 6;
  const now = performance.now.bind(performance);
  const mounted = Promise.withResolvers();
  let rows = 0, pending = 0, longest = 0;
  t.mock.method(performance, "now", () => now() + msPerRow * rows);

  function Row() {
    if (!pending) {
      const start = process.threadCpuUsage();
      setImmediate(() => {
        const { user, system } = process.threadCpuUsage(start);
        longest = Math.max(longest, pending * msPerRow + (user + system) / 1000);
        pending = 0;
      });
    }
    rows++;
    pending++;
    return h("b");
  }

  function Long() {
    React.useEffect(() => { mounted.resolve(); }, []);
    return h("p", null, Array.from({ length: 30 }, (_, i) => h(Row, { key: i })));
  }

  async function check() {
    await mounted.promise;
    await nextTurn(); // Let the tap queued by the last batch run too.
    assert.ok(rows >= 30, `only ${rows} rows drawn`);
    assert.ok(longest < 90, `${Math.round(longest)} ms of work before a tap could run`);
    return rows;
  }
  return { Long, check };
}
