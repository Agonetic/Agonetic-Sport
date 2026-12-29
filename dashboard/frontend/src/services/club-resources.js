// The server seeds the same values the browser would read for this club.
export const clubPowerKey = (season, clubId) =>
  `power-ranking:club:${season || "none"}:${clubId || "none"}`;
/** Names, in the page's `resourceUntil`, until when its HTML may show the club's own figures. */
export const clubFiguresKey = (clubId) => `club-figures:${clubId}`;
/** What the page's first view shows of the club beside its own read: its place, its centiles (club-scout.js, clubFirst). */
export const clubFirstKey = (season, clubId) =>
  `club-first:${season || "none"}:${clubId || "none"}`;
