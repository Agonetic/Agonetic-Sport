/** Sent with each jump below, for the header that hides and comes back with the scroll (hooks/useSecondaryNavTakeover.js). */
export const TAB_START = "vega:tab-start";

function jump(top) {
  window.scrollBy({ top, behavior: "instant" });
  window.dispatchEvent(new Event(TAB_START));
}

/**
 * A tab chosen while its bar is stuck to the top of the screen opens at its start, under the bar, not at the height the
 * previous tab was read to. To be called before the new tab is drawn: `bar` is the sticky element, `panelId` its panel.
 * Returns where the panel now starts on the screen, for `holdStart`, or null when nothing had to move.
 */
export function showFromStart(bar, panelId) {
  const panel = document.getElementById(panelId);
  if (!bar || !panel) return null;
  const gap = parseFloat(getComputedStyle(bar).marginBottom) || 0;
  const start = bar.getBoundingClientRect().bottom + gap;
  const above = panel.getBoundingClientRect().top - start;
  if (above >= 0) return null;
  jump(above);
  return start;
}

/** Once the new tab is drawn: what it adds or takes away above the bar does not move its start. */
export function holdStart(panelId, start) {
  const panel = document.getElementById(panelId);
  if (start == null || !panel) return;
  const top = panel.getBoundingClientRect().top - start;
  if (Math.abs(top) >= 0.5) jump(top);
}
