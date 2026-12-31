// From a local assistant-enabled build: node tests/e2e/assistant-entry.e2e.mjs http://127.0.0.1:3306
// The person, the allowance and the streamed answer are all simulated.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { accountStandIn } from "./support/account-stand-in.mjs";

const { chromium } = createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
);
const { origin, hostname } = new URL(
  process.argv[2] || "http://127.0.0.1:3306",
);
assert.ok(
  ["localhost", "127.0.0.1", "[::1]"].includes(hostname),
  "use a local build",
);
const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM_PATH,
});
try {
  for (const [width, draft, example] of [
    [390, "Mes premiers mots", ""],
    [1280, "Mes propres mots", "Une suggestion"],
    [390, "", "Une suggestion"],
  ]) {
    const page = await browser.newPage({ viewport: { width, height: 844 } });
    const account = accountStandIn();
    account.state.session = true;
    const asked = [];
    const scripts = Promise.withResolvers();
    await page.addInitScript(() => {
      localStorage.setItem("vega.account.hint.v1", "1");
      localStorage.setItem(
        "vega.consent.v1",
        JSON.stringify({ measurement: false, at: new Date().toISOString() }),
      );
    });
    await page.route("**/*", async (route) => {
      const request = route.request();
      const url = new URL(request.url());
      if (url.origin !== origin) return route.abort();
      if (request.resourceType() === "script") await scripts.promise;
      if (url.pathname === "/api/assistant") {
        asked.push(request.postDataJSON().question);
        if (asked.length > 1)
          return route.fulfill({
            status: 429,
            json: {
              ok: false,
              error: {
                code: "QUOTA_REACHED",
                scope: "week",
                level: 2,
                resetsOn: "2027-01-04",
              },
            },
          });
        return route.fulfill({
          contentType: "text/event-stream",
          body: 'event: text\ndata: {"text":"Réponse simulée"}\n\nevent: done\ndata: {"stop":"end","used":7,"resetsOn":"2027-01-04"}\n\n',
        });
      }
      const reply =
        url.pathname === "/api/account/assistant"
          ? [200, { level: 2, used: 0, resetsOn: "2027-01-04" }]
          : account.answer(request.method(), url.pathname, null);
      if (reply) return route.fulfill({ status: reply[0], json: reply[1] });
      return route.continue();
    });

    const response = await page.goto(
      origin + "/assistant?q=" + encodeURIComponent(example),
      { waitUntil: "commit" },
    );
    assert.equal(response.status(), 200);
    const field = page.locator("main textarea");
    await field.waitFor();
    if (draft) await field.fill(draft);
    const ready = page.waitForResponse(origin + "/api/account/assistant");
    scripts.resolve();
    await ready;
    const expected = draft || example;
    assert.equal(
      await field.inputValue(),
      expected,
      "a draft typed before the page loads takes precedence",
    );
    assert.deepEqual(asked, []);
    await page.locator("main form button[type=submit]").click();
    await page.getByText("Réponse simulée").waitFor();
    const week = page.locator("main form ~ p span", { hasText: "7" });
    await week.waitFor();
    assert.equal(
      await week.locator("circle").last().getAttribute("stroke-dasharray"),
      "7 100",
    );
    await page.reload();
    await page.getByText("Réponse simulée").waitFor();
    assert.deepEqual(asked, [expected]);
    // The week used up in another tab: said with its day, and the conversation stays.
    await field.fill("Encore une");
    await page.locator("main form button[type=submit]").click();
    await page.getByText("Votre limite de la semaine est atteinte").waitFor();
    assert.match(await page.locator("main").innerText(), /4 janvier/);
    assert.equal(await field.count(), 0);
    assert.ok(await page.getByText("Réponse simulée").isVisible());
    console.log(
      width,
      draft ? "draft" : "suggestion",
      "kept, sent once, restored, its week shown then used up",
    );
    await page.close();
  }
} finally {
  await browser.close();
}
