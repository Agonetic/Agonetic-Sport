/**
 * Until when a page kept by the hosting may show what it was made with (docs/FAILURE_MODES_SITE_SPEED.md, OP-8): it can
 * be served hours or days later. The end of the next of its `matches`, which changes it, and a day at most. A match
 * that has just ended may not be counted yet: ten minutes, twice the time the page is kept for.
 */
const MINUTE = 60_000,
  HOUR = 60 * MINUTE;

/** A match's end, and when it is surely counted. Without its hour, a match is any time of its day. */
function endOf({ date, time_utc }) {
  const kickoff = Date.parse(time_utc),
    day = Date.parse(date);
  return Number.isFinite(kickoff)
    ? [kickoff + 105 * MINUTE, kickoff + 4 * HOUR]
    : [day, day + 28 * HOUR];
}

export function shownUntil(matches, now) {
  let until = now + 24 * HOUR;
  for (const match of matches || []) {
    const [ends, counted] = endOf(match);
    if (counted > now)
      until = Math.min(until, Math.max(ends, now + 10 * MINUTE));
  }
  return until;
}

/**
 * The same rule for what the server kept: for how many seconds none of the `matches` has changed it, `mostS` at most. An
 * answer no older is as good as a page kept since then. None while one of them may have just ended.
 */
export function unchangedS(matches, now, mostS) {
  let since = now - mostS * 1000;
  for (const match of matches || []) {
    const [ends, counted] = endOf(match);
    if (ends <= now) since = Math.max(since, Math.min(counted, now));
  }
  return (now - since) / 1000;
}
