/** Keep the complete evidence in results, shortening the console preview only. */
export function recordChecks(results, limit = 900) {
  return (id, expected, actual, pass) => {
    results.push({ id, expected, actual, pass: Boolean(pass) });
    console.log(`${pass ? "PASS" : "FAIL"} ${id} — ${expected}\n      ${JSON.stringify(actual).slice(0, limit)}`);
  };
}

/** Replay only the initial document. Each route owns its internal address and the HTML it measures. */
export function routeDocument(page, target, { vercel, lang, internal, capture }) {
  return page.route(
    (url) => url.pathname === target.pathname && url.search === target.search,
    async (intercepted) => {
      if (intercepted.request().resourceType() !== "document") return intercepted.continue();
      const { path, matched } = internal(target);
      const response = await fetch(vercel + path, {
        headers: { "x-matched-path": matched, cookie: `vega.lang=${lang}` },
      });
      const body = await response.text();
      capture?.(body);
      await intercepted.fulfill({ status: response.status, contentType: "text/html; charset=utf-8", body });
    },
  );
}
