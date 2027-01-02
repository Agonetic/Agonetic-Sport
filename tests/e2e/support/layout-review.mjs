/** Record layout diagnostics with the viewport that produced each one. */
export async function setupLayoutReview(page, origin, width, { lang, theme, errors }) {
  await page
    .context()
    .addCookies([{ name: "vega.lang", value: lang, url: origin }]);
  await page.addInitScript(
    ({ lang, theme }) => {
      localStorage.setItem("statarena.language", lang);
      localStorage.setItem("statarena.theme", theme);
    },
    { lang, theme },
  );
  page.on("pageerror", (error) =>
    errors.push([width, error.message.slice(0, 200)]),
  );
  page.on("console", (m) => {
    if (
      m.type() === "error" &&
      /hydration|React error|unique.*key|TypeError|ReferenceError/i.test(
        m.text(),
      )
    )
      errors.push([width, m.text().slice(0, 190)]);
  });
  page.setDefaultTimeout(15500);
}

/** Identical player views on the profile and side-by-side comparison pages. */
export function playerViewports() {
  return (process.env.WIDTHS || "320,375,390,430,1440").split(",").map((value) => {
    const width = Number(value);
    const height = { 320: 568, 375: 667, 390: 844, 430: 932 }[width] || 940;
    const mobile = width < 700;
    return { viewport: { width, height }, isMobile: mobile, hasTouch: mobile, locale: "fr", colorScheme: "dark" };
  });
}
