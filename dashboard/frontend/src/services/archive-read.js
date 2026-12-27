/**
 * What the archives page reads, for the browser (components/Archive.jsx) and for the page's HTML
 * (server/directory-bootstrap.js): the same address under the same key, or the list would be read again.
 */
export const ARCHIVE_PAGE_SIZE = 50;

export const archiveQuery = (params) =>
  new URLSearchParams(
    Object.entries(params)
      .filter(
        ([, value]) => value !== undefined && value !== null && value !== "",
      )
      .sort(([a], [b]) => a.localeCompare(b)),
  ).toString();

export const archiveReadKey = (generation, query) =>
  `archive:read:${generation}:${query}`;

/** The list the page opens on when its address asks for nothing: the first page of a season, every competition. */
export const openingArchiveQuery = (season) =>
  archiveQuery({
    season,
    competition: "all",
    page: 1,
    limit: ARCHIVE_PAGE_SIZE,
  });

/** What an address may ask of the archives beyond that list: a season, a competition, a search, a page, a match. */
export const ARCHIVE_ASKS = ["as", "ac", "aq", "ap", "av", "m", "v"];

/** The same, for the page's HTML to ask the address before the page's code (components/IfOld.jsx). */
export const ARCHIVE_ASKED = `/[?&](${ARCHIVE_ASKS.join("|")})=./.test(location.search)`;
