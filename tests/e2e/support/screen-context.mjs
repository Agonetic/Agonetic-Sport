import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";

/** One fresh browser per screen. Each review keeps its own timeout, errors and capture checks. */
export async function visitScreens(root, out, scenario, screens, { tools = false } = {}) {
  await mkdir(out, { recursive: true });
  for (const [engine, width, lang = "fr", height] of screens) {
    const phone = width < 600;
    const light = tools ? width === 390 : phone;
    const theme = light ? "light" : "dark";
    const name = `${engine.name()}-${width}${lang === "fr" && !tools ? "" : `-${lang}`}`;
    const browser = await engine.launch();
    try {
      const context = await browser.newContext({
        viewport: { width, height: height ?? (phone ? 844 : 950) },
        locale: lang,
        colorScheme: theme,
        ...(phone
          ? { isMobile: true, hasTouch: true, deviceScaleFactor: 2 }
          : {}),
      });
      await context.addCookies([{ name: "vega.lang", value: lang, url: root }]);
      await context.addInitScript((value) => {
        if (location.protocol === "about:") return;
        localStorage.setItem(
          "vega.consent.v1",
          JSON.stringify({ measurement: false, at: new Date().toISOString() }),
        );
        if (value) localStorage.setItem("statarena.theme", value);
      }, tools ? null : theme);
      const page = await context.newPage();
      const $ = (...args) => page.locator(...args);
      const act = (locator) => (phone ? locator.tap() : locator.click());
      const fits = async (state) => {
        const wide = await page.evaluate(
          () =>
            document.documentElement.scrollWidth -
            document.documentElement.clientWidth,
        );
        assert.ok(wide <= 0, `${name} ${state}: the page scrolls sideways`);
      };
      const save = (state, options) => page.screenshot({
        path: `${out}/${name}-${state}.png`,
        animations: "disabled",
        ...options,
      });
      await scenario({ page, $, act, fits, save, phone, width, lang, name });
    } finally {
      await browser.close();
    }
  }
}
