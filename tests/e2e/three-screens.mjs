import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { chromium, webkit, devices } = require(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
);

export async function reviewScreens(root, dir, scenario) {
  await mkdir(dir, { recursive: true });

  for (const width of [1440, 390, 320]) {
    const mobile = width < 600;
    const browser = await (mobile ? webkit : chromium).launch();
    try {
      const page = await browser.newPage({
        ...(mobile ? devices["iPhone 13"] : {}),
        viewport: { width, height: mobile ? 844 : 960 },
        locale: "fr",
        colorScheme: mobile ? "light" : "dark",
      });
      const pageErrors = [];
      page.on("pageerror", (error) => pageErrors.push(error.message));
      await page
        .context()
        .addCookies([{ name: "vega.lang", value: "fr", url: root }]);
      await page.addInitScript(() =>
        localStorage.setItem(
          "vega.consent.v1",
          JSON.stringify({ measurement: false, at: new Date().toISOString() }),
        ),
      );
      const click = (node) => (mobile ? node.tap() : node.click());
      const saveDirectory = async (name, selector, ...message) => {
        const overflow = await page
          .locator(selector)
          .evaluateAll((nodes) =>
            nodes
              .filter((n) => n.scrollWidth > n.clientWidth + 1)
              .map((n) => n.className || n.tagName),
          );
        assert.deepEqual(overflow, [], ...message);
        await page.screenshot({
          path: dir + "/" + width + "-" + name + ".png",
          scale: "css",
          animations: "disabled",
        });
      };
      await scenario({ page, width, mobile, click, pageErrors, saveDirectory });
    } finally {
      await browser.close();
    }
  }
}
