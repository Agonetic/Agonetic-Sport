// The server seeds the same values the browser would read for this club.
export const clubPowerKey = (season, clubId) =>
  `power-ranking:club:${season || "none"}:${clubId || "none"}`;
/** Names, in the page's `resourceUntil`, until when its HTML may show the club's own figures. */
export const clubFiguresKey = (clubId) => `club-figures:${clubId}`;
