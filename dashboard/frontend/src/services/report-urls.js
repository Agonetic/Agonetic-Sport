/**
 * The addresses of a report and of its images, as the site writes them. The report routes accept these
 * spellings and no other (src/server/report-data.js, reportQuery). A module of its own, without imports:
 * the read API's tests import the report route, and through it this file only, never the site's helpers.
 */
export function reportUrl(id, season) {
  return `/api/rapport?${new URLSearchParams({ id, ...(season ? { season } : {}) })}`;
}

export function reportImageUrl(id, n, season, lang) {
  return `/api/rapport/image?${new URLSearchParams({ id, n: String(n), ...(season ? { season } : {}), ...(lang ? { lang } : {}) })}`;
}

/** Keep the exact query spelling except for a season slash written by hand. */
export function matchesSearch(url, address) {
  const search = address.slice(address.indexOf("?"));
  return url.search === search || url.search === search.replace("%2F", "/");
}
