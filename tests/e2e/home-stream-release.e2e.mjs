// Run against a production home page with a result and a player of the week.
// PLAYWRIGHT_CORE=... node tests/e2e/home-stream-release.e2e.mjs HOME_URL
import assert from "node:assert/strict";
import http from "node:http";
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

for (const query of ["", "?league=all"]) {
  const path = new URL("/" + query, home);
  test(
    `desktop opens the received header when delivery stops before the cards on ${path.search || "/"}`,
    { timeout: 15000 },
    async (t) => {
      const html = await (await fetch(path)).text();
      const cut = html.indexOf("</header>");
      assert.ok(cut > html.indexOf("</head>"), "the real header was sent");
      // A selected scope uses the dynamic stream, where there is no guarantee of a complete week.
      const streaming = !!query;
      if (streaming) {
        assert.match(
          html,
          /<template id="B:\d+"/,
          "exercise the streaming route",
        );
        assert.doesNotMatch(
          html.slice(0, cut),
          /<link[^>]+rel="expect"[^>]+blocking="render"/,
          "never hold a dynamic page for later chunks",
        );
      } else {
        const head = html.slice(0, html.indexOf("</head>"));
        const hint = head.match(/<link[^>]+rel="expect"[^>]+>/)?.[0] || "";
        assert.match(
          hint,
          /blocking="render"/,
          "the wide home can paint an incomplete summary",
        );
        assert.match(
          hint,
          /media="\(min-width: 980px\) and \(scripting: enabled\)"/,
        );
        assert.ok(head.indexOf(hint) < head.indexOf('id="vega-page-shown"'));
        const marker = hint.match(/href="#([^"]+)"/)[1];
        const end = html.indexOf(`id="${marker}"`);
        assert.ok(html.indexOf('class="home-potw-id"') > cut);
        // A marker inside the still hidden player segment can unblock
        // rendering before its final packet calls React's reveal script.
        const release = html.indexOf(
          '$RC("',
          html.indexOf('class="home-potw-id"'),
        );
        assert.ok(
          release > cut && end > release && end < html.indexOf("self.__next_f"),
          "the cards must have their reveal queued before the hint is satisfied",
        );
      }
      const server = http.createServer((req, res) => {
        if (req.url === path.pathname + query) {
          res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
          res.write(html.slice(0, cut + "</header>".length));
          return;
        }
        http
          .get(new URL(req.url, home), (r) => {
            res.writeHead(r.statusCode, r.headers);
            r.pipe(res);
          })
          .on("error", () => res.destroy());
      });
      await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
      t.after(() => {
        server.closeAllConnections();
        server.close();
      });
      const origin = "http://127.0.0.1:" + server.address().port;
      for (const javaScriptEnabled of [true, false]) {
        const context = await browser.newContext({
          javaScriptEnabled,
          viewport: { width: 1350, height: 940 },
        });
        try {
          await context.route("**/*", (route) =>
            new URL(route.request().url()).origin === origin
              ? route.continue()
              : route.abort(),
          );
          const page = await context.newPage();
          // A page timer cannot observe paint with scripting disabled.
          const session = await context.newCDPSession(page);
          await session.send("Page.enable");
          await session.send("Page.setLifecycleEventsEnabled", {
            enabled: true,
          });
          const painted = new Promise((resolve) => {
            session.on("Page.lifecycleEvent", ({ name }) => {
              if (name === "firstContentfulPaint") resolve();
            });
          });
          await page.goto(origin + path.pathname + query, {
            waitUntil: "commit",
          });
          await painted;
          assert.ok(await page.locator("header.topbar").first().isVisible());
          assert.equal(await page.locator(".home-motw").count(), 0);
        } finally {
          await context.close();
        }
      }
    },
  );
}
