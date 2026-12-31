// Run against the production home with the current week and the consent bar.
// Count geometry reads, not elapsed time, so CPU and network load cannot mask
// an unnecessary layout in the task that makes the navigation interactive.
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
  const phone = width === 412;
  test(`home at ${width}px leaves the header alone without a title anchor or secondary navigation`, async (t) => {
    const page = await browser.newPage({
      viewport: { width, height: phone ? 823 : 940 },
      isMobile: phone,
      hasTouch: phone,
    });
    t.after(() => page.close());
    await page.addInitScript(() => {
      const rect = Element.prototype.getBoundingClientRect;
      window.unusedHeaderReads = 0;
      Element.prototype.getBoundingClientRect = function (...args) {
        if (
          this.matches("header.topbar") &&
          !document.querySelector(
            "#main [data-secondary-nav], #main h1:not(.sr-only), #main h1[data-phone-title]",
          )
        ) {
          window.unusedHeaderReads++;
        }
        return rect.apply(this, args);
      };
    });
    const response = await page.goto(home);
    assert.equal(response.status(), 200);
    await page.locator(".home-motw").waitFor();
    await page.locator(".consent").waitFor();
    await page.evaluate(() => document.fonts.ready);
    if (phone) {
      await page.evaluate(() =>
        window.scrollTo({ top: 500, behavior: "instant" }),
      );
      await page.locator(".topbar.is-scrolled").waitFor();
      await page.locator(".tabbar.is-mini").waitFor();
      await page.evaluate(() =>
        window.scrollTo({ top: 0, behavior: "instant" }),
      );
      await page.locator(".topbar:not(.is-scrolled)").waitFor();
      await page.locator(".tabbar:not(.is-mini)").waitFor();
    }
    assert.equal(await page.locator("#main [data-secondary-nav]").count(), 0);
    assert.equal(await page.evaluate(() => window.unusedHeaderReads), 0);
  });
}

test("phone highlights the current link without reading back the width it just set", async (t) => {
  const page = await browser.newPage({
    viewport: { width: 412, height: 823 },
    isMobile: true,
    hasTouch: true,
  });
  t.after(() => page.close());
  await page.addInitScript(() => {
    window.lensReadbacks = 0;
    const width = Object.getOwnPropertyDescriptor(
      HTMLElement.prototype,
      "offsetWidth",
    );
    Object.defineProperty(HTMLElement.prototype, "offsetWidth", {
      ...width,
      get() {
        if (this.matches(".tabbar-lens") && this.style.width)
          window.lensReadbacks++;
        return width.get.call(this);
      },
    });
  });
  await page.goto(home);
  await page.waitForFunction(() => {
    const current = document.querySelector('.tabbar-item[aria-current="page"]');
    const glass = document.querySelector(".tabbar-lens");
    if (!current || !glass || glass.getAnimations().length) return false;
    const a = current.getBoundingClientRect();
    const b = glass.getBoundingClientRect();
    return (
      a.width > 0 &&
      Math.abs(a.x - b.x) <= 1 &&
      Math.abs(a.width - b.width) <= 1
    );
  });
  assert.equal(await page.evaluate(() => window.lensReadbacks), 0);
});

// The banner, the glass and the anchored results strip share the first layout.
// Count what the application asks the browser to do before user input.
test("reuse the delivered sizes and the server's position on a phone", async (t) => {
  const page = await browser.newPage({
    viewport: { width: 412, height: 823 },
    isMobile: true,
    hasTouch: true,
  });
  t.after(() => page.close());
  await page.addInitScript(() => {
    const count = (window.placements = { strip: 0, banner: 0, bar: 0 });
    const left = Object.getOwnPropertyDescriptor(
      Element.prototype,
      "scrollLeft",
    );
    Object.defineProperty(Element.prototype, "scrollLeft", {
      ...left,
      set(value) {
        if (this.matches(".home-ticker")) count.strip++;
        left.set.call(this, value);
      },
    });
    let measuredBanner = false;
    const Observer = window.ResizeObserver;
    window.ResizeObserver = class extends Observer {
      constructor(fn) {
        super((entries, observer) => {
          if (entries.some((e) => e.target.matches(".consent")))
            measuredBanner = true;
          fn(entries, observer);
        });
      }
    };
    for (const name of ["offsetWidth", "offsetHeight"]) {
      const size = Object.getOwnPropertyDescriptor(HTMLElement.prototype, name);
      Object.defineProperty(HTMLElement.prototype, name, {
        ...size,
        get() {
          if (this.matches(".consent") && !measuredBanner) count.banner++;
          if (this.matches(".tabbar")) count.bar++;
          return size.get.call(this);
        },
      });
    }
  });
  await page.goto(home, { waitUntil: "networkidle" });
  await page.waitForFunction(() => {
    const nav = document.querySelector(".home-ticker");
    const banner = document.querySelector(".consent");
    const bar = document.querySelector(".tabbar");
    return (
      nav?.hasAttribute("data-watch") &&
      banner &&
      bar &&
      parseFloat(getComputedStyle(document.body).paddingBottom) ===
        banner.offsetHeight + 12
    );
  });
  const result = await page.evaluate(() => {
    const bounds = (selector) =>
      document.querySelector(selector).getBoundingClientRect();
    const strip = bounds(".home-ticker");
    const next = bounds(".home-ticker [data-ticker-anchor]");
    const consent = bounds(".consent");
    const bar = bounds(".tabbar");
    return {
      fits: next.left >= strip.left - 1 && next.right <= strip.right + 1,
      separate: consent.bottom <= bar.top + 1,
      ...window.placements,
    };
  });
  assert.deepEqual(result, {
    fits: true,
    separate: true,
    strip: 1,
    banner: 0,
    bar: 0,
  });
});

// A straight stretch has a single displacement throughout each row.
// Observe the work only between allocating and writing the navigation map.
test("the glass computes the straight section once per row and keeps the exact bend", async (t) => {
  const page = await browser.newPage({
    viewport: { width: 412, height: 823 },
    isMobile: true,
    hasTouch: true,
  });
  t.after(() => page.close());
  await page.addInitScript(() => {
    // Also cover the software fallback in full.
    window.OffscreenCanvas = undefined;
    const proto = CanvasRenderingContext2D.prototype;
    const create = proto.createImageData;
    const put = proto.putImageData;
    const hypot = Math.hypot;
    let active;
    let middle;
    window.bends = [];
    Math.hypot = function (...args) {
      if (active && args[0] === 0) middle++;
      return hypot(...args);
    };
    proto.createImageData = function (...args) {
      if (this.canvas.width > this.canvas.height && this.canvas.width >= 100) {
        active = this;
        middle = 0;
      }
      return create.apply(this, args);
    };
    proto.putImageData = function (image, ...args) {
      if (active === this) {
        active = null;
        const { width, height, data } = image;
        const radius = height / 2;
        const pixel = new Uint8ClampedArray(4);
        let wrong = 0;
        for (let y = 0; y < height; y++) {
          for (let x = 0; x < width; x++) {
            const dx =
              x + 0.5 - Math.min(Math.max(x + 0.5, radius), width - radius);
            const dy = y + 0.5 - radius;
            const distance = hypot(dx, dy);
            const inset = radius - distance;
            const bend =
              inset > 0 && inset < 16 && distance > 0
                ? (1 - inset / 16) ** 2
                : 0;
            pixel[0] = 128 + (bend ? (dx / distance) * bend * 127 : 0);
            pixel[1] = 128 + (bend ? (dy / distance) * bend * 127 : 0);
            pixel[2] = 128;
            pixel[3] = 255;
            for (let c = 0; c < 4; c++)
              if (pixel[c] !== data[4 * (y * width + x) + c]) wrong++;
          }
        }
        window.bends.push({ width, height, middle, wrong });
      }
      return put.call(this, image, ...args);
    };
  });
  await page.goto(home);
  await page.locator(".tabbar.is-refracting").waitFor();
  await page.setViewportSize({ width: 341, height: 764 });
  await page.waitForFunction(
    () => new Set(window.bends.map((b) => b.width)).size > 1,
  );
  for (const map of await page.evaluate(() => window.bends)) {
    assert.equal(map.wrong, 0);
    assert.ok(map.middle <= map.height, JSON.stringify(map));
  }
});

test("the phone transfers the same map without a main canvas pixel write", async (t) => {
  const versions = [];
  for (const fallback of ["", "canvas", "bitmap"]) {
    const page = await browser.newPage({
      viewport: { width: 412, height: 823 },
      isMobile: true,
      hasTouch: true,
    });
    t.after(() => page.close());
    await page.addInitScript((fallback) => {
      if (fallback === "canvas") window.OffscreenCanvas = undefined;
      const ctx = HTMLCanvasElement.prototype.getContext;
      const put = CanvasRenderingContext2D.prototype.putImageData;
      window.writes = 0;
      HTMLCanvasElement.prototype.getContext = function (kind, ...args) {
        if (fallback === "bitmap" && kind === "bitmaprenderer") return null;
        return ctx.call(this, kind, ...args);
      };
      CanvasRenderingContext2D.prototype.putImageData = function (...args) {
        if (this.canvas.width > this.canvas.height && this.canvas.width >= 100)
          window.writes++;
        return put.apply(this, args);
      };
    }, fallback);
    await page.goto(home);
    await page.locator(".tabbar.is-refracting").waitFor();
    const snapshots = [];
    for (const width of [412, 341]) {
      await page.setViewportSize({ width, height: 823 });
      await page.waitForFunction(() => {
        const nav = document.querySelector(".tabbar");
        const map = nav.querySelector("feImage");
        return (
          Number(map.getAttribute("width")) === nav.offsetWidth &&
          map.getAttribute("href")
        );
      });
      snapshots.push(
        await page.locator(".tabbar feImage").evaluate(async (map) => {
          const image = new Image();
          image.src = map.getAttribute("href");
          await image.decode();
          const canvas = document.createElement("canvas");
          canvas.width = image.naturalWidth;
          canvas.height = image.naturalHeight;
          canvas.getContext("2d").drawImage(image, 0, 0);
          return canvas.toDataURL();
        }),
      );
    }
    versions.push({
      snapshots,
      writes: await page.evaluate(() => window.writes),
    });
  }
  for (const sample of versions.slice(1)) {
    assert.ok(sample.writes >= 2);
    assert.ok(
      sample.snapshots.every((value, i) => value === versions[0].snapshots[i]),
      "the decoded maps must match at each width",
    );
  }
  assert.equal(versions[0].writes, 0);
});

// Phones reserve the banner height on the body. The results and all
// their children don't have to inherit each change to that height.
test("only the phone page edge needs the consent height, including after a resize", async (t) => {
  const page = await browser.newPage({
    viewport: { width: 412, height: 823 },
    isMobile: true,
    hasTouch: true,
  });
  t.after(() => page.close());
  await page.goto(home);
  await page.locator(".consent").waitFor();
  const states = [];
  for (const width of [412, 1280, 390]) {
    const phone = width <= 640;
    await page.setViewportSize({ width, height: 823 });
    await page.waitForFunction((phone) => {
      const height = document.querySelector(".consent").offsetHeight;
      const style = getComputedStyle(
        phone ? document.body : document.querySelector(".site-footer"),
      );
      const space = parseFloat(phone ? style.paddingBottom : style.marginTop);
      return Math.abs(space - height - (phone ? 12 : 32)) < 1;
    }, phone);
    if (!phone) {
      states.push(
        await page
          .locator(".home-tick")
          .first()
          .evaluate((tick) => ({
            height:
              parseFloat(
                getComputedStyle(tick).getPropertyValue("--consent-h"),
              ) || 0,
            reads: 0,
          })),
      );
      continue;
    }
    states.push(
      await page.evaluate(() => {
        const fixture = getComputedStyle(document.querySelector(".home-tick"));
        const footer = document.querySelector(".site-footer");
        let reads = 0;
        const rect = footer.getBoundingClientRect;
        footer.getBoundingClientRect = function () {
          reads++;
          return rect.call(this);
        };
        window.dispatchEvent(new Event("scroll"));
        delete footer.getBoundingClientRect;
        return {
          height: parseFloat(fixture.getPropertyValue("--consent-h")) || 0,
          reads,
        };
      }),
    );
  }
  await page.setViewportSize({ width: 1280, height: 823 });
  await page.goto(new URL("/confidentialite", home).href);
  await page.locator(".consent").waitFor();
  await page.waitForFunction(() => {
    const toc = document.querySelector(".legal-toc");
    const banner = document.querySelector(".consent");
    return (
      banner &&
      toc &&
      Math.abs(
        parseFloat(getComputedStyle(toc).getPropertyValue("--consent-h")) -
          banner.offsetHeight,
      ) < 1
    );
  });
  assert.deepEqual(
    states,
    Array.from({ length: 3 }, () => ({ height: 0, reads: 0 })),
  );
});

// A change of line count in the banner should only move the page edge.
// Measure the style work on the settled page, excluding the initial load. A single
// update reaching even half the main content indicates a page-wide restyle.
test("a taller consent bar leaves the match list's styles alone", async (t) => {
  const page = await browser.newPage({
    viewport: { width: 412, height: 823 },
    isMobile: true,
    hasTouch: true,
  });
  t.after(() => page.close());
  await page.goto(home, { waitUntil: "networkidle" });
  const bar = page.locator(".consent");
  await bar.waitFor();
  const metrics = () =>
    page.evaluate(() => ({
      nodes: document.querySelectorAll("main *").length,
      height: document.querySelector(".consent").offsetHeight,
      space: parseFloat(getComputedStyle(document.body).paddingBottom),
      top: document.querySelector(".home-ticker").getBoundingClientRect().top,
    }));
  const before = await metrics();
  assert.ok(before.nodes > 0 && before.space === before.height + 12);
  const cdp = await page.context().newCDPSession(page);
  const styles = [];
  cdp.on("Tracing.dataCollected", ({ value }) => {
    for (const e of value)
      if (e.name === "UpdateLayoutTree") styles.push(e.args.elementCount);
  });
  await cdp.send("Tracing.start", {
    transferMode: "ReportEvents",
    categories: "devtools.timeline",
  });
  await bar.evaluate((e) => {
    e.style.minHeight = e.offsetHeight + 20 + "px";
  });
  await page.waitForFunction(
    (old) =>
      parseFloat(getComputedStyle(document.body).paddingBottom) === old + 20,
    before.space,
  );
  const current = await metrics();
  const complete = new Promise((ok) => cdp.once("Tracing.tracingComplete", ok));
  await cdp.send("Tracing.end");
  await complete;
  assert.equal(current.top, before.top);
  assert.equal(current.space, current.height + 12);
  assert.ok(
    styles.length && Math.max(...styles) < before.nodes / 2,
    "resized banner restyled the page " +
      JSON.stringify({ styles, main: before.nodes }),
  );
});
