/**
 * What « Direct » shows first, for the HTML of a match in play: the feed's state as the page is made, the lines of its
 * chances and the names of its players. On a slow phone they came 5 to 6 s after the tap: the page's code, then the live
 * settings, then the state (docs/audits/2026-12-29/FAILURE_MODES_LIVE_MATCH.md).
 */
import { isLiveWindow } from "../services/live-client.js";
import { liveFirstKey, liveRunning } from "../services/match-live.js";
import { matchPageResources } from "../services/match-page-reads.js";
import { readBeside, within } from "./page-read.js";

// The hosting makes the page again every minute while somebody opens it.
const READ = Object.freeze({
  waitMs: 400,
  bareMs: 900,
  budgetMs: 4000,
  keptS: 120,
  revalidate: 60,
});
/** Past that the visitor sees the skeleton, as before: a goal or a card would be missing. */
const SHOWN_MS = 120_000;

/** `{ resources, until }`, or null: a match that is not in play, a live that is off, an answer that is late or refused. */
export async function liveMatchResources(
  fetchJson,
  manifest,
  match,
  now,
  leftMs = Infinity,
) {
  if (!isLiveWindow(match, now) || !(Date.parse(match.timeUtc) <= now))
    return null;
  const { id } = match;
  let at = now;
  const read = (path) =>
    within(
      readBeside(
        fetchJson,
        path,
        READ,
      )({ onAt: (kept) => (at = Math.min(at, kept)) }),
      leftMs,
    );
  const parts = [
    `/api/forecasts/live?match=${id}`,
    `/api/matches/${id}/lineups`,
  ];
  const [config, live, ...bodies] = await Promise.all(
    ["/live/config", `/live/matches/${id}`, ...parts].map(read),
  );
  if (!config?.enabled || live?.match !== id || !liveRunning(live)) return null;
  return {
    resources: {
      [liveFirstKey(id)]: live,
      ...matchPageResources(
        manifest,
        { id },
        Object.fromEntries(
          parts.map((part, i) => [
            part,
            bodies[i] && { status: 200, body: bodies[i] },
          ]),
        ),
        ["lineups"],
      ),
    },
    until: at + SHOWN_MS,
  };
}
