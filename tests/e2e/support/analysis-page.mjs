// Runs a scenario on a desktop and on two phones, in the languages it is given.
import { createRequire } from "node:module";
import { mkdir } from "node:fs/promises";
import assert from "node:assert/strict";
const { chromium, webkit } = createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
);
export const SCREENS = [
  [chromium, 1440],
  [webkit, 1440],
  [webkit, 390],
  [webkit, 320],
];

export const EXTENDED_SCREENS = [
  ...SCREENS,
  [chromium, 1440, "ru"],
  [webkit, 390, "de"],
];

export const TOOL_SCREENS = [
  [chromium, 1440, "fr", 900],
  [webkit, 390, "fr", 844],
  [webkit, 320, "fr", 640],
  [chromium, 1100, "en", 760],
  [webkit, 1440, "fr", 900],
  [chromium, 1440, "de", 900],
  [webkit, 390, "ru", 844],
];

export function selectScreens(screens, only) {
  if (!only) return screens;
  const selected = screens.filter(([engine, width, lang = "fr"]) => {
    const key = `${engine.name()}-${width}`;
    return only === `${key}-${lang}` || (lang === "fr" && only === key);
  });
  assert.ok(selected.length, `No screen matches ${only}`);
  return selected;
}

export async function onToolScreens(root, out, only, scenario) {
  const screens = selectScreens(TOOL_SCREENS, only);
  await onScreens(root, out, async ({ page, $, act, name, phone, lang }) => {
    const tap = (selector) => act($(selector).first());
    const open = async (path, wait) => {
      await page.goto(root + path, { waitUntil: "domcontentloaded" });
      await $(wait).first().waitFor();
    };
    await scenario({ page, $, tap, open, name, phone, lang });
  }, screens, { tools: true });
}

export async function onScreens(root, out, scenario, screens = SCREENS, { tools = false } = {}) {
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
      page.setDefaultTimeout(tools ? 25000 : 60000);
      const errors = [];
      page.on("pageerror", (error) => {
        // How WebKit reports a read cancelled by leaving the page.
        if (!/due to access control checks/.test(error.message))
          errors.push(error.message);
      });
      page.on("console", (m) => {
        if (
          m.type() === "error" &&
          /hydrat|unique.*key|TypeError|ReferenceError/i.test(m.text())
        )
          errors.push(m.text().slice(0, 200));
      });
      const $ = (selector, options) => page.locator(selector, options);
      const act = (locator) => (phone ? locator.tap() : locator.click());
      const snap = async (state) => {
        const wide = await page.evaluate(
          () =>
            document.documentElement.scrollWidth -
            document.documentElement.clientWidth,
        );
        assert.ok(wide <= 0, `${name} ${state}: the page scrolls sideways`);
        // A key shown as is: a text missing from this language's pack.
        assert.doesNotMatch(
          await $("[data-analysis]").first().innerText(),
          /analysis\.[a-z]+|\{[a-z]+\}|\bNaN\b|\bundefined\b/,
          `${name} ${state}`,
        );
        await page.screenshot({
          path: `${out}/${name}-${state}.png`,
          fullPage: true,
          animations: "disabled",
        });
      };
      const open = (path, query) => {
        const url = new URL(path, root);
        for (const [key, value] of Object.entries(query))
          url.searchParams.set(key, value);
        return page.goto(url.href, { waitUntil: "domcontentloaded" });
      };
      await scenario({ page, $, act, snap, open, phone, width, lang, name });
      assert.deepEqual(errors, [], name);
      console.log("ok", name);
    } finally {
      await browser.close();
    }
  }
}
