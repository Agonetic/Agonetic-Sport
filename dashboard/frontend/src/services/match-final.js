/**
 * The end of a match on its page. The base has the score first, the events and the statistics some minutes later, each on
 * its own: until they are there, the feed's blocks stay (docs/audits/2026-12-26/FAILURE_MODES_FINAL_WHISTLE.md).
 */
import { isLiveWindow } from "./live-client.js";
import { liveShootout, liveStatRows } from "./match-live.js";
import { isFull } from "./remote-match.js";

export const CORE_TERMINAL_STATUSES = new Set([
  "finished",
  "abandoned",
  "postponed",
  "canceled",
  "awarded",
]);

/** The edge keeps a 404 up to a minute: what the final page did not get is asked once more after it (ms). */
export const ABSENT_KEPT = 75_000;

/** Nothing more is awaited from the base. `eventsDue`: the feed has events that the base has not yet. */
export function isSettled(match, now, { eventsDue = false } = {}) {
  if (!CORE_TERMINAL_STATUSES.has(match.status)) return false;
  if (match.summaryState === "pending") return false;
  if (match.status !== "finished") return true;
  return (
    (isFull(match) && !eventsDue) ||
    !isLiveWindow({ ...match, status: "in_play" }, now)
  );
}

/** The feed has events and has not been told that the base has them. */
export const eventsAhead = (feed) =>
  Boolean(feed?.events?.length) && feed.families?.events !== "core";

/** Whether the base has them: a failed read says no, the next one will tell. */
export const hasEvents = (id, read, signal) =>
  read(`/api/matches/${encodeURIComponent(id)}/events`, { signal }).then(
    () => true,
    () => false,
  );

/** The final page would lose what the feed of a finished match shows: its statistics or its events. */
export const feedAhead = (feed, match) =>
  feed?.status === "finished" &&
  (eventsAhead(feed) ||
    (!match.stats?.length &&
      Boolean(liveStatRows({ ...feed, families: null }, match))));

// A retained feed can still supply the timeline. Only discard attempts from a
// superseded shoot-out, which would otherwise reconstruct the old result.
function finalShootout(feed, match) {
  const pair = match.penalties;
  if (pair === undefined) return feed;
  const previous = liveShootout(feed, match);
  if (!previous && !pair) return feed;
  if (pair && pair.every((n, i) => n === previous?.totals?.[i])) return feed;
  return {
    ...feed,
    penalties: pair ? { home: pair[0], away: pair[1] } : null,
    period: !pair && feed.period === "penalties" ? null : feed.period,
    events: feed.events?.filter((e) => e.period !== "penalties"),
  };
}

/** The feed beside a result the base has: one that still says "in play" is late, and the base's score is the right one, even
 * once the feed was told of it: a result corrected since reaches the feed later. */
export function feedAfterResult(feed, match) {
  if (!feed || match.status !== "finished") return feed;
  if (feed.status !== "finished")
    return match.summaryState === "pending" ? feed : null;
  const { home, away } = match;
  if (home.score == null || away.score == null) return feed;
  const resolved = finalShootout(feed, match);
  // Equal scores at 90 and full time cannot exclude scoreless extra time.
  // A new event in that period can precede the summary. A kick cannot.
  const extraTime =
    eventsAhead(resolved) &&
    resolved.events.some((e) => !e.cancelled && e.period === "extra_time")
      ? true
      : match.extraTime;
  const result =
    typeof extraTime === "boolean" ? { ...resolved, extraTime } : resolved;
  if (match.summaryState === "pending") return result;
  if (
    feed.families?.score === "core" &&
    feed.score?.home === home.score &&
    feed.score?.away === away.score
  )
    return result;
  return {
    ...result,
    score: { ...feed.score, home: home.score, away: away.score },
    families: { ...feed.families, score: "core" },
  };
}

const ALL_LIVE = { score: "live", events: "live", stats: "live" };

/** The feed as its blocks read it while they stay: as between the whistle and the base's score. */
export const heldFeed = (feed) => ({ ...feed, families: ALL_LIVE });
