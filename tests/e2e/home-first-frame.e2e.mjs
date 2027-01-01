// PLAYWRIGHT_CORE=... node tests/e2e/home-first-frame.e2e.mjs HOME_URL
// Use a production build serving a week with a featured match and player.
// Deliver the real server stream before hydration. Exercise the two orders a
// browser can choose when a timer and a paint are both due, and a hidden tab.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { after } from "node:test";

const { chromium } = createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
);
const home = process.argv[2] || "http://localhost:3000/";
const browser = await chromium.launch({
  executablePath: process.env.CHROME_PATH,
});
after(() => browser.close());

for (const [mode, width = 1350] of [
  ["first frame"],
  ["late content"],
  ["hidden tab"],
  ["hidden before paint"],
  // In the stacked layout the player sits below the match. The existing
  // zero-delay task can show them without holding up the first paint.
  ["stacked layout", 390],
  ["stacked layout", 979],
  ["first frame", 980],
  ["calendar"],
]) {
  test(`server content is ready without an extra paint or grace period — ${mode} at ${width}px`, async (t) => {
    const page = await browser.newPage({
      viewport: { width, height: 940 },
    });
    t.after(() => page.close());
    await page.route("**/*", (route) =>
      route.request().resourceType() === "script"
        ? route.abort()
        : route.continue(),
    );
    await page.addInitScript((mode) => {
      // Hold the first frame and timers separately. Never advance time by the
      // usual fallback grace period. A hidden tab has timers but no frame.
      const frames = [];
      const timers = [];
      const frame = () => {
        for (const fn of frames.splice(0)) fn(performance.now());
      };
      if (mode === "hidden tab")
        Object.defineProperty(document, "visibilityState", { value: "hidden" });
      window.requestAnimationFrame = (fn) => {
        frames.push(fn);
        if (
          mode === "late content" &&
          document.querySelector(".home-skeleton") &&
          !document.querySelector("[data-server-home]")
        )
          frame();
        return frames.length;
      };
      window.setTimeout = (fn, delay, ...args) => {
        if (delay <= 0) timers.push(() => fn(...args));
        return timers.length;
      };
      window.resumeHome = frame;
      window.advanceHome = () => {
        if (mode === "hidden before paint") {
          Object.defineProperty(document, "visibilityState", {
            value: "hidden",
            configurable: true,
          });
          document.dispatchEvent(new Event("visibilitychange"));
        }
        if (mode === "first frame") frame();
        else for (const tick of timers.splice(0)) tick();
      };
    }, mode);
    const url = mode === "calendar" ? new URL("/matchs", home).href : home;
    const response = await page.goto(url, { waitUntil: "domcontentloaded" });
    assert.equal(response.status(), 200);
    const result = await page.evaluate((mode) => {
      const selectors =
        mode === "calendar"
          ? [".calendar-page", ".calendar-strip"]
          : [
              "[data-server-home] .home-motw",
              "[data-server-home] .home-potw-id",
              // The strip can arrive in its own completed server segment.
              ".home-ticker .home-tick-top",
            ];
      const nodes = selectors.map((s) => document.querySelector(s));
      if (nodes.some((node) => !node))
        throw new Error(`Missing server content for ${mode}`);
      window.advanceHome();
      const shown = () =>
        nodes.every(
          (node) =>
            node.isConnected &&
            (mode === "calendar" || node.closest("[data-server-home]")) &&
            node.getClientRects().length > 0,
        );
      const ready = shown();
      if (mode === "hidden before paint") {
        delete document.visibilityState;
        document.dispatchEvent(new Event("visibilitychange"));
        window.resumeHome();
      }
      return [
        ready,
        shown() && document.querySelectorAll(selectors[0]).length === 1,
      ];
    }, mode);
    assert.deepEqual(
      result,
      [true, true],
      "server-rendered content should already be on screen",
    );
  });
}
