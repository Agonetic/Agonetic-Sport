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
  test(`a fresh ${width}px visitor gets translated shots without a second strip`, async (t) => {
    const p = await browser.newPage(options);
    t.after(() => p.close());
    // A previous visitor can have opened a match on this server. Their
    // detailed glossary must not change the HTML a fresh client hydrates.
    const document = await p.request.get(home);
    const href = (await document.text()).match(/href="(\/matchs\?[^"]+)"/)?.[1];
    assert.ok(href, "use a week with a featured match");
    const match = await p.request.get(
      new URL(href.replaceAll("&amp;", "&"), home).href,
    );
    assert.equal(match.status(), 200);
    const errors = [];
    p.on("pageerror", (e) => errors.push(e.message));
    await p.route("**/i18n/details/**", (r) => r.abort());
    await p.addInitScript(() => {
      new MutationObserver(() => {
        window.firstStrip ??= window.document.querySelector(".home-ticker");
        window.firstBody ||=
          window.document.querySelector(".home-shot-body")?.textContent;
      }).observe(window.document, { subtree: true, childList: true });
    });
    await p.goto(home, { waitUntil: "networkidle" });
    await p.locator(".home-ticker[data-watch]").waitFor();
    const state = await p.evaluate(() => ({
      retained:
        window.firstStrip === window.document.querySelector(".home-ticker"),
      initial: window.firstBody,
      current: window.document.querySelector(".home-shot-body")?.textContent,
      text: window.document.querySelector(".home-motw").textContent,
    }));
    assert.deepEqual(errors, []);
    assert.ok(state.retained, "the initial match strip was replaced");
    assert.ok(state.initial, "use a featured shot with a known body part");
    assert.equal(state.current, state.initial);
    assert.doesNotMatch(state.text, /chart\.(body|sit)\./);
  });
  test(`the whole strip stays accessible before and after scrolling at ${width}px`, async (t) => {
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
        links: nav.querySelectorAll("a[href]").length,
      };
    });
    assert.ok(initial.anchor && initial.visible && initial.drawn);
    const cdp = await p.context().newCDPSession(p);
    const label = await strip.getAttribute("aria-label");
    const readable = async () => {
      const { nodes } = await cdp.send("Accessibility.getFullAXTree");
      const byId = new Map(nodes.map((n) => [n.nodeId, n]));
      const nav = nodes.find(
        (n) => n.role?.value === "navigation" && n.name?.value === label,
      );
      assert.ok(nav);
      const names = [];
      const visit = (node) => {
        if (node.role?.value === "link") names.push(node.name?.value);
        for (const child of node.childIds || []) visit(byId.get(child));
      };
      visit(nav);
      assert.equal(
        names.filter(Boolean).length,
        initial.links,
        "match and club links must be announced before scrolling",
      );
      return names;
    };
    const announced = await readable();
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
      assert.deepEqual(await readable(), announced);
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
      ].map((node) => node.currentSrc || node.src);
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

test("small badges load behind the featured crests and remain visible", async (t) => {
  const page = await browser.newPage({
    viewport: { width: 412, height: 823 },
    isMobile: true,
    hasTouch: true,
  });
  t.after(() => page.close());
  await page.goto(home, { waitUntil: "networkidle" });
  const badges = page.locator(
    ".home-ticker .home-crest-xs img, .home-motw .home-meta .home-crest-xs img",
  );
  const visible = await badges.evaluateAll(async (images) => {
    const shown = images.filter((img) => {
      const box = img.getBoundingClientRect();
      return (
        box.width &&
        box.left >= 0 &&
        box.right <= innerWidth &&
        box.top < innerHeight
      );
    });
    await Promise.all(shown.map((img) => img.decode()));
    return shown.map((img) => [img.loading, img.fetchPriority]);
  });
  assert.ok(visible.length >= 3, "use a week with club and competition badges");
  for (const badge of visible) assert.deepEqual(badge, ["lazy", "low"]);
});

test("successful direct images skip building the fallback request", async (t) => {
  const page = await browser.newPage();
  t.after(() => page.close());
  await page.addInitScript(() => {
    const encode = window.encodeURIComponent;
    window.encodedImages = [];
    window.encodeURIComponent = (value) => {
      if (
        typeof value === "string" &&
        value.startsWith("https://cdn.pitchapi.dev/images/")
      )
        window.encodedImages.push(value.split("/").pop());
      return encode(value);
    };
  });
  await page.goto(home, { waitUntil: "networkidle" });
  await page.locator(".home-ticker[data-watch]").waitFor();
  const result = await page.evaluate(() => {
    const copies = new Set(
      [...document.querySelectorAll("[data-media-state=ready] img")]
        .filter((img) => img.src.includes("/data/sources/"))
        .map((img) => img.src.split("/").pop()),
    );
    return [
      copies.size,
      window.encodedImages.filter((file) => copies.has(file)).length,
    ];
  });
  assert.ok(result[0] > 2, "use a week with available image copies");
  assert.equal(result[1], 0, "prepared unused fallback addresses");
});

test("kickoffs shared by several games only need one local date per zone", async (t) => {
  const page = await browser.newPage();
  t.after(() => page.close());
  await page.addInitScript(() => {
    const original = Intl.DateTimeFormat.prototype.formatToParts;
    const seen = new WeakMap();
    window.days = { calls: 0, repeated: 0 };
    Intl.DateTimeFormat.prototype.formatToParts = function (value) {
      let instants = seen.get(this);
      if (instants === undefined) {
        const { locale, year, month, day } = this.resolvedOptions();
        instants =
          locale === "en-CA" && year && month && day ? new Set() : null;
        seen.set(this, instants);
      }
      if (instants && Number.isFinite(+value)) {
        window.days.calls++;
        if (instants.has(+value)) window.days.repeated++;
        instants.add(+value);
      }
      return original.apply(this, arguments);
    };
  });
  await page.goto(home, { waitUntil: "networkidle" });
  await page.locator(".home-ticker[data-watch]").waitFor();
  const { calls, repeated } = await page.evaluate(() => window.days);
  assert.ok(calls > 0);
  assert.equal(repeated, 0, "the same instant was formatted again at startup");
});

test("the first cards keep their place when the weekly strip arrives later", async (t) => {
  const page = await browser.newPage({ viewport: { width: 412, height: 823 } });
  t.after(() => page.close());
  const html = await (await page.request.get(home)).text();
  // React can flush the cards first and send the results in the next segment.
  const strip = html.indexOf('class="home-ticker"');
  const cards = html.indexOf('class="home-bento"');
  assert.ok(cards > 0 && strip > 0);
  const cut = html.lastIndexOf("<div hidden id=", strip);
  assert.ok(cut > cards, "use a long week with a separate streamed strip");
  const slow = html.slice(0, cut) + "</body></html>";
  const positions = [];
  for (const body of [slow, html]) {
    await page.route("**/*", (route) => {
      const request = route.request();
      if (request.isNavigationRequest())
        return route.fulfill({ contentType: "text/html", body });
      return request.resourceType() === "script"
        ? route.abort()
        : route.continue();
    });
    await page.goto(home);
    await page.locator(".home-bento").waitFor();
    if (body === slow)
      assert.equal(await page.locator(".home-ticker").count(), 0);
    await page.evaluate(() => document.fonts.ready);
    const tops = [];
    for (const width of [320, 412, 768, 1350]) {
      await page.setViewportSize({ width, height: 900 });
      tops.push(
        await page
          .locator(".home-bento")
          .evaluate((el) => el.getBoundingClientRect().top),
      );
    }
    positions.push(tops);
    await page.unrouteAll();
  }
  await page.locator(".home-ticker").waitFor();
  for (const [i, top] of positions[0].entries())
    assert.ok(Math.abs(top - positions[1][i]) <= 2, JSON.stringify(positions));
});

test("the strip arrives complete and hydrates independently of the featured match", async (t) => {
  const page = await browser.newPage({
    viewport: { width: 1350, height: 900 },
  });
  t.after(() => page.close());
  await page.addInitScript(() => {
    new MutationObserver(() => {
      window.servedStrip ??= document.querySelector(".home-ticker");
    }).observe(document, { subtree: true, childList: true });
  });
  await page.goto(home, { waitUntil: "networkidle" });
  const nav = page.locator(".home-ticker[data-watch]");
  await nav.waitFor();
  const state = await nav.evaluate((strip) => {
    const controls = strip.previousElementSibling;
    const start = controls.previousSibling;
    return {
      retained: strip === window.servedStrip,
      // React's completed server boundary begins just before the controls.
      independent: start.nodeType === Node.COMMENT_NODE && start.data === "$",
      left: strip.scrollLeft,
      end: strip.scrollWidth - strip.clientWidth,
    };
  });
  assert.ok(state.retained, "the strip was replaced during startup");
  assert.ok(
    state.independent,
    "the whole strip shares the main hydration task",
  );
  const right = state.left < state.end / 2;
  await page
    .locator(".ticker-controls button")
    .nth(right ? 1 : 0)
    .click();
  await page.waitForFunction(
    (left) => document.querySelector(".home-ticker").scrollLeft !== left,
    state.left,
  );
});

test("the title race stays available to navigation on a short phone", async (t) => {
  // Keep the third card beyond Chrome's look-ahead distance. A taller
  // screen can already be close enough to lay it out on arrival.
  const height = 690;
  const p = await browser.newPage({
    viewport: { width: 412, height },
    isMobile: true,
    hasTouch: true,
  });
  t.after(() => p.close());
  await p.goto(home, { waitUntil: "networkidle" });
  const race = p.locator(".home-bento .home-race");
  await race.waitFor({ state: "attached" });
  const initial = await race.evaluate((el) => ({
    top: el.parentElement.getBoundingClientRect().top,
    drawn: el.checkVisibility({ contentVisibilityAuto: true }),
  }));
  assert.ok(initial.top > 2.5 * height, "need a week with both featured cards");
  assert.equal(
    initial.drawn,
    true,
    "the race controls must be reachable before scrolling",
  );
  await race.evaluate((el) =>
    el.parentElement.scrollIntoView({ behavior: "instant" }),
  );
  await p.waitForFunction(() =>
    document
      .querySelector(".home-race")
      .checkVisibility({ contentVisibilityAuto: true }),
  );
  const tab = race.locator("button[data-league][aria-pressed=false]").first();
  const league = await tab.getAttribute("data-league");
  await tab.click();
  await race.locator(`[data-league="${league}"][aria-pressed=true]`).waitFor();
});

for (const [label, selector, expected] of [
  ["photo", ".home-potw-id .home-avatar-xl", "auto"],
  ["badge", ".home-motw .home-meta .home-crest-xs", "low"],
])
  test(`a missing ${label} copy falls back once without taking priority on a phone`, async (t) => {
    const page = await browser.newPage({
      viewport: { width: 412, height: 823 },
      isMobile: true,
      hasTouch: true,
    });
    t.after(() => page.close());
    const picture = page.locator(`${selector} img`);
    await page.goto(home, { waitUntil: "networkidle" });
    const source = await picture.evaluate((img) => img.src);
    const id = new URL(source).pathname.split("/").pop().split(".")[0];
    let attempts = 0;
    let release;
    const delayed = new Promise((resolve) => {
      release = resolve;
    });
    await page.route(source, (route) => route.abort());
    await page.route("**/api/assets?*", async (route) => {
      if (!decodeURIComponent(route.request().url()).includes(id))
        return route.continue();
      attempts++;
      await delayed;
      await route.fulfill({
        contentType: "image/svg+xml",
        body: '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32"><circle cx="16" cy="16" r="15"/></svg>',
      });
    });
    const fallback = page.waitForRequest(
      (r) =>
        r.url().includes("/api/assets?") &&
        decodeURIComponent(r.url()).includes(id),
    );
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.locator(selector).scrollIntoViewIfNeeded();
    await fallback;
    await page.setViewportSize({ width: 390, height: 823 });
    release();
    await page.locator(`${selector}[data-media-state=ready] img`).waitFor();
    const result = await picture.evaluate((img) => [
      img.naturalWidth,
      img.fetchPriority,
    ]);
    assert.deepEqual(result, [32, expected]);
    assert.equal(attempts, 1);
  });

test("the visible second row joins the first desktop layout", async (t) => {
  const p = await browser.newPage({ viewport: { width: 1350, height: 940 } });
  t.after(() => p.close());
  await p.route("**/*", (route) =>
    route.request().resourceType() === "script"
      ? route.abort()
      : route.continue(),
  );
  await p.goto(home, { waitUntil: "load" });
  const race = p.locator(".home-bento .home-race");
  await race.waitFor();
  const visible = await race.evaluate((el) =>
    [...el.parentElement.parentElement.children]
      .filter((card) => card.getBoundingClientRect().top < innerHeight)
      .map((card) => getComputedStyle(card).contentVisibility),
  );
  assert.ok(
    visible.length > 2,
    "need a week with the title race below the featured cards",
  );
  assert.ok(
    visible.every((mode) => mode === "visible"),
    "a visible card first lays out at placeholder size",
  );
});
