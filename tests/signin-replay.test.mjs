// The replay's clock beside the sign-in form (docs/COMPTES_SITE.md, section 13).
// A phone held sideways has the two columns of a computer: the finished match is drawn there, as under reduced motion.
import assert from "node:assert/strict";
import test from "node:test";
import { openPage } from "./support/drive-component.mjs";
import { compile, React, src } from "./support/render-component.mjs";

// A last-minute goal exercises both the slow motion and the hold before the next match.
function match(id, side, minute = 42) {
  return {
    id,
    home: { id: "a", name: "A" },
    away: { id: "b", name: "B" },
    goals: [{ minute, side, player: "P" }],
    points: [...Array(minute).fill([0.4, 0.3, 0.3]), side === "home" ? [1, 0, 0] : [0, 0, 1]],
  };
}

async function screen(t, { still = "", observe = true, last } = {}) {
  const page = openPage(t);
  const frames = new Map(), watches = [], scene = {};
  let id = 0, now = 0, renders = 0, tree;
  class Observer {
    constructor(tell) {
      this.see = (...states) => React.act(() => tell(states.map((isIntersecting) => ({ isIntersecting }))));
      watches.push(this);
    }
    observe(node) { this.node = node; }
    disconnect() { this.node = null; }
  }
  const browser = {
    requestAnimationFrame: (draw) => (frames.set(++id, draw), id),
    cancelAnimationFrame: (key) => frames.delete(key),
    IntersectionObserver: observe ? Observer : undefined,
  };
  for (const [name, value] of Object.entries(browser)) {
    const before = Object.getOwnPropertyDescriptor(globalThis, name);
    t.after(() => before ? Object.defineProperty(globalThis, name, before) : delete globalThis[name]);
    globalThis[name] = value;
  }
  t.mock.method(performance, "now", () => now);
  const listeners = new Set();
  page.window.matchMedia = (query) => ({
    get matches() { return Boolean(still) && query.split(", ").includes(still); },
    addEventListener(type, fn) { if (type === "change") listeners.add(fn); },
    removeEventListener(type, fn) { if (type === "change") listeners.delete(fn); },
  });
  t.mock.method(globalThis, "fetch", async () => ({
    ok: true, json: () => ({ replays: [match(1, "away", last), match(2, "home")] }),
  }));
  const { default: SignInScene } = await compile("components/SignInScene.jsx", {
    "./signin-scene-styles.js": await src("components/signin-scene-styles.js"),
    "lucide-react": { Pause: () => null, Play: () => null },
    "../hooks/useBoxWidth.js": () => [() => {}, 350],
    "../hooks/useCrestColours.js": () => ({}),
    "../services/replay-scene.js": await src("services/replay-scene.js"),
    "../services/format.js": { percent: String },
    "./HomeCommon.jsx": { clubLabel: String },
    "./UI.jsx": { Media: () => null },
    "../i18n/I18nProvider.jsx": { useI18n: () => ({ t: String }) },
  });
  const result = await page.mount(SignInScene);
  const replay = result.find(() => true);
  function Probe() {
    renders++;
    tree = replay.type(replay.props);
    // Stand in for React attaching the scene to a DOM node.
    const ref = tree.props.ref;
    React.useLayoutEffect(() => {
      if (ref) ref.current = scene;
      return () => { if (ref) ref.current = null; };
    }, [ref]);
    return null;
  }
  const render = page.place();
  await render(React.createElement(React.StrictMode, null, React.createElement(Probe)));
  const score = () => tree.props.children[0].props.children[1].props.children;
  const choices = () => tree.props.children[2].props.children[0];
  const pause = () => tree.props.children[2].props.children[1];
  return {
    frames, watches, scene, listeners,
    motion: (next) => React.act(() => {
      still = next;
      for (const fn of listeners) fn({ matches: Boolean(next) });
    }),
    renders: () => renders,
    time: () => score()[1].props.children,
    goals: () => score()[0].props.children.map((b) => b.props.children),
    selected: () => choices().findIndex((b) => b.props["aria-pressed"]),
    select: (i) => React.act(() => choices()[i].props.onClick()),
    pause: () => React.act(() => pause().props.onClick()),
    see: (...states) => watches.at(-1)?.see(...states),
    leave: () => render(null),
    async step(count = 1, interval = 50) {
      for (let i = 0; i < count; i++) {
        now += interval;
        assert.ok(frames.size <= 1, "a single animation loop");
        const draws = [...frames.values()];
        frames.clear();
        await React.act(() => draws.forEach((draw) => draw(now)));
      }
    },
  };
}

test("V2 the clock runs only while the scene is visible and ignores a late notification after teardown", async (t) => {
  const s = await screen(t);
  await s.step(1, 5000);
  assert.equal(s.frames.size, 0, "wait for the initial observation");
  assert.equal(s.watches.filter((w) => w.node === s.scene).length, 1);
  await s.see(true, false);
  assert.equal(s.frames.size, 0);
  await s.see(true);
  await s.step(2);
  assert.equal(s.time(), "41′");
  await s.see(false);
  assert.equal(s.frames.size, 0);
  const before = s.renders();
  await s.step(1, 60000);
  assert.equal(s.renders(), before);
  await s.see(false, true);
  await s.step(1, 10);
  assert.equal(s.time(), "41′", "no catch-up after returning");
  await s.step();
  assert.equal(s.time(), "common.finished");
  await s.leave();
  await s.see(true);
  assert.ok(s.watches.every((w) => !w.node));
  assert.equal(s.frames.size, 0);
});

test("V2 the finished score stays drawn once, then the next match starts on time", async (t) => {
  const s = await screen(t);
  await s.see(true);
  await s.step(3);
  assert.deepEqual(s.goals(), [0, 1]);
  assert.equal(s.time(), "common.finished");
  const drawn = s.renders();
  await s.step(20);
  assert.equal(s.renders(), drawn, "no redraws during the hold");
  await s.see(false);
  await s.step(1, 30000);
  await s.see(true);
  // From 42.05, ten slow steps of 0.1575 minutes and 41 of 0.35 reach 57.975.
  await s.step(31);
  assert.equal(s.selected(), 0);
  assert.equal(s.time(), "common.finished");
  await s.step();
  assert.equal(s.selected(), 1);
  assert.equal(s.time(), "0′");
  assert.deepEqual(s.goals(), [0, 0]);
});

test("V8 nothing moves on a phone held sideways", async (t) => {
  const s = await screen(t, { still: "(max-height: 500px) and (pointer: coarse)" });
  await s.see(true);
  assert.deepEqual(s.goals(), [0, 1]);
  assert.equal(s.time(), "common.finished");
  assert.equal(s.frames.size, 0);
});

test("V2 switching to reduced motion during a replay stops at the result until the visitor starts it", async (t) => {
  const s = await screen(t);
  await s.see(true);
  await s.step();
  assert.equal(s.frames.size, 1);
  await s.motion("(prefers-reduced-motion: reduce)");
  assert.equal(s.time(), "common.finished");
  assert.equal(s.frames.size, 0);
  assert.deepEqual(s.goals(), [0, 1]);
  assert.equal(s.listeners.size, 1);
  await s.step(60);
  assert.equal(s.selected(), 0);
  await s.pause();
  await s.step(3);
  assert.equal(s.time(), "1′");
  await s.motion("");
  assert.equal(s.time(), "1′");
  await s.leave();
  assert.equal(s.listeners.size, 0);
  assert.equal(s.frames.size, 0);
});

test("V3 the first fraction after ninety minutes never produces 90+0", async (t) => {
  const s = await screen(t, { last: 94 });
  await s.see(true);
  await s.step(141); // From 41 at seven minutes per second, 90.35 minutes.
  assert.equal(s.time(), "90′");
  await s.step(2);
  assert.equal(s.time(), "90+1′");
  await s.step(10);
  assert.equal(s.time(), "common.finished");
});

test("V2 leaving and returning respects pause, selection and reduced motion", async (t) => {
  const s = await screen(t, { still: "(prefers-reduced-motion: reduce)" });
  await s.see(true);
  assert.deepEqual(s.goals(), [0, 1]);
  await s.select(1);
  assert.deepEqual(s.goals(), [1, 0]);
  assert.equal(s.frames.size, 0);
  await s.pause();
  await s.step(3);
  assert.equal(s.time(), "1′");
  await s.pause();
  await s.see(false);
  await s.see(true);
  assert.equal(s.time(), "1′");
  assert.equal(s.frames.size, 0);
});

test("V2 without an observer the replay still plays, pauses and restarts", async (t) => {
  const s = await screen(t, { observe: false });
  await s.step(3);
  assert.equal(s.time(), "common.finished");
  await s.pause();
  assert.equal(s.frames.size, 0);
  await s.pause();
  await s.step();
  assert.equal(s.time(), "0′");
  await s.select(1);
  assert.equal(s.selected(), 1);
  assert.equal(s.time(), "0′");
});
