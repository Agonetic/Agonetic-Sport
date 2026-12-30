import { useLayoutEffect, useRef } from "react";
import { barHeight, holdStart, showFromStart } from "../services/tab-start.js";

/**
 * Gives what a bar of tabs calls just before it opens the tab `next`: it opens at its start (tab-start.js), whatever
 * comes and goes above the bar with it, like a match's figures or a player's filters, or within it, like a line.
 */
export function useTabStart(tabs, panelId, open) {
  // Without the bar's own height, which the new tab can change.
  const start = useRef(null);
  useLayoutEffect(() => {
    if (start.current != null)
      holdStart(panelId, start.current + barHeight(tabs.current));
    start.current = null;
  }, [open, panelId]);
  return (next) => {
    const top = showFromStart(tabs.current, panelId);
    start.current =
      next === open || top == null ? null : top - barHeight(tabs.current);
  };
}
