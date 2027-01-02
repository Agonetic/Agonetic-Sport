import { TAB_START } from "./secondary-nav.js";

function jump(top) {
  window.scrollBy({ top, behavior: "instant" });
  window.dispatchEvent(new Event(TAB_START));
}

/** What sticks: the tabs, or the row that holds them with their page's filters (the players', on a computer). */
const stuckBar = (tabs) => tabs?.closest?.("[data-secondary-nav]") ?? tabs;
/** A tab without filters can leave that row a line shorter. */
export const barHeight = (tabs) => stuckBar(tabs)?.offsetHeight || 0;

/**
 * A tab chosen while its bar is stuck to the top of the screen opens at its start, under the bar, not at the height the
 * previous tab was read to. To be called before the new tab is drawn: `tabs` are in the bar, `panelId` is their panel.
 * Returns where the panel now starts on the screen, for `holdStart`, or null when nothing had to move.
 */
export function showFromStart(tabs, panelId) {
  const bar = stuckBar(tabs),
    panel = document.getElementById(panelId);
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

export function tabKeyIndex(key, index, length) {
  if (key === "ArrowRight") return (index + 1) % length;
  if (key === "ArrowLeft") return (index + length - 1) % length;
  if (key === "Home") return 0;
  if (key === "End") return length - 1;
}
