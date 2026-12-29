import { useLayoutEffect, useRef } from "react";
import { holdStart, showFromStart } from "../services/tab-start.js";

/**
 * Gives what a bar of tabs calls just before it opens the tab `next`: it opens at its start (tab-start.js), whatever
 * comes and goes above the bar with it, like a match's figures or a player's filters.
 */
export function useTabStart(bar, panelId, open) {
  const start = useRef(null);
  useLayoutEffect(() => {
    holdStart(panelId, start.current);
    start.current = null;
  }, [open, panelId]);
  return (next) => {
    const top = showFromStart(bar.current, panelId);
    start.current = next === open ? null : top;
  };
}
