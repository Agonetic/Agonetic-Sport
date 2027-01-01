import test from "node:test";
import assert from "node:assert/strict";
import { compile } from "./support/render-component.mjs";

async function sample(t, interactionCount) {
  const handlers = {}, observers = {}, sent = [];
  const page = {
    location: { pathname: "/matchs" },
    addEventListener(name, fn) { handlers[name] = fn; },
    removeEventListener(name) { delete handlers[name]; },
  };
  class Observer {
    constructor(fn) { this.fn = fn; }
    observe({ type }) { observers[type] = this; }
    takeRecords() { return this.pending || []; }
    disconnect() { this.closed = true; }
  }
  let close;
  t.after(() => close?.());
  for (const [name, value] of Object.entries({
    window: page,
    document: page,
    PerformanceObserver: Observer,
    performance: { interactionCount, getEntriesByType: () => [{ responseStart: 72 }] },
    navigator: { sendBeacon: (path, body) => sent.push({ path, body }) },
  })) {
    const saved = Object.getOwnPropertyDescriptor(globalThis, name);
    Object.defineProperty(globalThis, name, { value, configurable: true });
    t.after(() => saved ? Object.defineProperty(globalThis, name, saved) : delete globalThis[name]);
  }
  const { default: Reporter } = await compile("components/WebVitalsReporter.jsx", {
    react: { useEffect(run) { close = run(); } },
  });
  t.mock.method(Math, "random", () => 0);
  Reporter();
  return {
    add(type, ...entries) { observers[type].fn({ getEntries: () => entries }); },
    queue(type, ...entries) { observers[type].pending = entries; },
    async hide() {
      page.visibilityState = "hidden";
      handlers.visibilitychange();
      handlers.pagehide();
      assert.equal(sent.length, 1);
      assert.equal(sent[0].path, "/api/vitals");
      const data = JSON.parse(await sent[0].body.text());
      assert.equal(data.path, "/matchs");
      return data.metrics;
    },
  };
}

test("CLS keeps the worst burst across deliveries and ignores recent input", async t => {
  const p = await sample(t);
  const shift = (startTime, value, hadRecentInput = false) => ({ startTime, value, hadRecentInput });
  p.add("layout-shift", shift(0, 0.08), shift(600, 0.25, true));
  p.add("layout-shift", shift(1000, 0.03), shift(1900, 0.04));
  p.add("layout-shift", shift(4400, 0.07));
  assert.equal((await p.hide()).CLS, 0.08);
});

test("CLS breaks a continuous burst at five seconds", async t => {
  const p = await sample(t);
  for (const startTime of [0, 800, 1600, 2400, 3200, 4000, 4800, 5000])
    p.add("layout-shift", { startTime, value: 0.02 });
  assert.equal((await p.hide()).CLS, 0.14);
});

const event = (interactionId, duration) => ({ interactionId, duration });
for (const count of [49, 50]) {
  test("INP uses the worst event per interaction at " + count + " interactions", async t => {
    const p = await sample(t);
    p.add("event", event(0, 1200), event(1, 504), event(1, 168));
    p.add("event", ...Array.from({ length: count - 1 }, (_, i) => event(i + 2, 48)));
    assert.equal((await p.hide()).INP, count === 49 ? 504 : 48);
  });
}

test("INP counts fast interactions and uses the final queued entry before sending", async t => {
  const p = await sample(t, 100);
  p.add("event", event(1, 504), event(2, 72), event(3, 48));
  p.queue("event", event(3, 88));
  assert.deepEqual(await p.hide(), { TTFB: 72, INP: 72 });
});

test("INP omits an unobserved rank rather than reporting the outlier", async t => {
  const p = await sample(t, 50);
  p.add("event", event(1, 504));
  assert.deepEqual(await p.hide(), { TTFB: 72 });
});
