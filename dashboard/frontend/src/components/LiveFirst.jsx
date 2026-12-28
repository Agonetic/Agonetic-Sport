import React from "react";
import { liveFirstScript } from "../services/live-first.js";

const EMPTY = { __html: "" };
/** `when` of a score written whether the match is under way or over. */
export const ANY_SCORE = "live final provisional";

/**
 * A place for the live score before the page's code (services/live-first.js): hidden, then filled by the inline
 * script with the goals of `side` ("home", "away", "both"); without a side, words it only uncovers. React leaves it
 * as it is and drops it once it has the score itself. `when`: the matches it is for, "live" (under way) alone unless
 * told: "final" (over, the base's score), "provisional" (over, still the feed's). A place that takes the score of a
 * match over needs a place for its words beside it.
 */
export function LiveFirstPlace({
  id,
  side,
  when,
  as: Tag = "span",
  children,
  ...rest
}) {
  return (
    <Tag
      {...rest}
      hidden
      suppressHydrationWarning
      data-live-first={id}
      data-live-side={side}
      data-live-when={when}
      dangerouslySetInnerHTML={side ? EMPTY : undefined}
    >
      {children}
    </Tag>
  );
}

/** The script, after the places it fills; `kickoffs` (ms) of the matches drawn in play or, on a page that may be kept,
 * to come: nothing is asked before. `finalSpan`: how long after them a final score is of use. In the server's HTML only:
 * a script React renders itself never runs. */
export function LiveFirstScript({ kickoffs, drawn, finalSpan }) {
  if (!kickoffs.length) return null;
  return (
    <div
      hidden
      suppressHydrationWarning
      dangerouslySetInnerHTML={
        typeof window === "undefined"
          ? {
              __html: `<script>${liveFirstScript([...new Set(kickoffs)], drawn, finalSpan)}</script>`,
            }
          : EMPTY
      }
    />
  );
}
