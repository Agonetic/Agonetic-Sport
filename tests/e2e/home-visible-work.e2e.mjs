// PLAYWRIGHT_CORE=... node tests/e2e/home-visible-work.e2e.mjs HOME_URL
// Use a long week with the featured match, player and at least one upcoming game.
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

for (const width of [412, 1350]) {
  const options = {
    viewport: { width, height: width === 412 ? 823 : 940 },
    isMobile: width === 412,
    hasTouch: width === 412,
  };
  test(`distant results skip layout but stay reachable at ${width}px`, async (t) => {
    const p = await browser.newPage(options);
    t.after(() => p.close());
    await p.goto(home, { waitUntil: "networkidle" });
    const strip = p.locator(".home-ticker");
    await strip.locator("[data-ticker-anchor]").waitFor({ state: "attached" });
    const initial = await strip.evaluate((nav) => {
      const cards = [...nav.querySelectorAll(".home-tick")];
      const rect = nav.getBoundingClientRect();
      const within = (node) => {
        const box = node.getBoundingClientRect();
        return box.right > rect.left && box.left < rect.right;
      };
      const drawn = (node) =>
        node
          .querySelector(".home-tick-top")
          .checkVisibility({ contentVisibilityAuto: true });
      const visible = cards.filter(within);
      return {
        total: cards.length,
        height: rect.height,
        anchor: within(nav.querySelector("[data-ticker-anchor]")),
        visible: visible.length,
        drawn: visible.every(drawn),
        skipped: cards.filter((c) => !within(c) && !drawn(c)).length,
      };
    });
    assert.ok(initial.anchor && initial.visible && initial.drawn);
    assert.ok(
      initial.skipped > 0,
      "a long strip should skip layout for distant results",
    );
    const links = strip.locator("a.home-tick-top");
    for (const link of [links.last(), links.first()]) {
      await link.focus();
      await link.evaluate((node) =>
        node.scrollIntoView({
          block: "nearest",
          inline: "center",
          behavior: "instant",
        }),
      );
      await p.waitForFunction(
        () =>
          document.activeElement?.matches(".home-tick-top") &&
          document.activeElement.checkVisibility({
            contentVisibilityAuto: true,
          }),
      );
      assert.ok(await link.isVisible());
      assert.equal(await strip.locator(".home-tick").count(), initial.total);
      assert.equal((await strip.boundingBox()).height, initial.height);
    }
  });
  test(`only above-the-fold featured images get a priority hint at ${width}px`, async (t) => {
    const p = await browser.newPage(options);
    t.after(() => p.close());
    const loaded = [];
    p.on("response", (r) => {
      if (r.request().resourceType() === "image" && r.ok())
        loaded.push(r.url());
    });
    await p.route("**/*", (route) =>
      route.request().resourceType() === "script"
        ? route.abort()
        : route.continue(),
    );
    await p.goto(home, { waitUntil: "load" });
    const player = p.locator(".home-potw-id .home-avatar-xl img");
    await player.waitFor({ state: "attached" });
    const info = await player.evaluate((img) => {
      const hints = [
        ...document.querySelectorAll("link[rel=preload][as=image]"),
      ]
        .filter(
          (link) =>
            link.fetchPriority === "high" &&
            (!link.media || matchMedia(link.media).matches),
        )
        .map((link) => link.href);
      const crests = [
        ...document.querySelectorAll(".home-motw .score-marks img"),
      ].map((node) => node.src);
      return {
        crests,
        hints,
        src: img.src,
        onScreen: img.getBoundingClientRect().top < innerHeight,
      };
    });
    assert.equal(info.crests.length, 2);
    assert.equal(info.onScreen, width > 979);
    for (const src of info.crests) assert.ok(info.hints.includes(src));
    assert.equal(
      info.hints.includes(info.src),
      info.onScreen,
      "a portrait below the match should not compete with the two crests",
    );
    await player.scrollIntoViewIfNeeded();
    await player.evaluate((img) => img.decode());
    assert.equal(loaded.filter((src) => src === info.src).length, 1);
  });
}
