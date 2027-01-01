import assert from "node:assert/strict";
import { mkdir, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { createRequire } from "node:module";
const { chromium } = createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
);

export async function reviewMatch(scenario, suffix = "") {
  const [, , origin, dir] = process.argv;
  const matchUrl = new URL(
    "/matchs?season=2026%2F2027&focus=europe&id=m_2ATpSk&competition=l_0bfbkO&sourceSeason=2026%2F2027&from=calendar&day=2026-12-09" +
      suffix,
    origin,
  );
  const log = { screens: [], errors: [], widths: [] };
  await mkdir(dir, { recursive: true });
  const browser = await chromium.launch();
  try {
    for (const width of (process.env.WIDTHS || "1440,1067,768,390,320")
      .split(",")
      .map(Number)) {
      const lang = process.env.LANG_CODE || "fr";
      const p = await browser.newPage({
        locale: lang,
        timezoneId: "Europe/Paris",
        colorScheme: process.env.THEME || "dark",
        viewport: { width, height: width > 640 ? 960 : 844 },
        isMobile: width <= 640,
        hasTouch: width <= 640,
      });
      await p
        .context()
        .addCookies([{ name: "vega.lang", value: lang, url: origin }]);
      await p.addInitScript(
        ({ lang, theme }) => {
          localStorage.setItem("statarena.language", lang);
          localStorage.setItem("statarena.theme", theme);
        },
        { lang, theme: process.env.THEME || "dark" },
      );
      p.on("pageerror", (err) => log.errors.push([width, err.message]));
      p.on("console", (m) => {
        if (
          m.type() === "error" &&
          /hydration|React error|unique.*key|TypeError|ReferenceError/i.test(
            m.text(),
          )
        )
          log.errors.push([width, m.text().slice(0, 200)]);
      });
      p.setDefaultTimeout(12500);
      const $ = (s) => p.locator(s);
      const snap = async (name, fullPage = false) => {
        const file = `${name}-${width}.png`;
        assert(
          await p.evaluate(
            () =>
              document.documentElement.scrollWidth <=
              document.documentElement.clientWidth + 1,
          ),
          `page overflow ${width} ${name}`,
        );
        await p.screenshot({
          path: join(dir, file),
          fullPage,
          animations: "disabled",
        });
        log.screens.push(file);
      };
      const tab = (view) => $('button[role=tab][id$="-' + view + '"]');
      const captureBanner = async (name) => {
        await p.evaluate(async () => {
          await document.fonts.ready;
          document.activeElement?.blur();
          window.scrollTo(0, 0);
        });
        await p.mouse.move(1, 1);
        assert.equal(await $(".ms-banner").count(), 1);
        await snap(name, true);
      };
      await scenario({
        origin,
        dir,
        matchUrl,
        width,
        lang,
        page: p,
        locator: $,
        snap,
        tab,
        captureBanner,
      });
      log.widths.push(width);
      await p.close();
    }
    assert.deepEqual(log.errors, []);
  } finally {
    await writeFile(join(dir, "review.json"), JSON.stringify(log, null, 2));
    await browser.close();
  }
}
