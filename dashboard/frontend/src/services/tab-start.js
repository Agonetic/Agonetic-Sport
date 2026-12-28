/**
 * A tab chosen while its bar is stuck to the top of the screen opens at its start, under the bar, not at the height the
 * previous tab was read to. To be called before the new tab is drawn: `bar` is the sticky element, `panelId` its panel.
 */
export function showFromStart(bar, panelId) {
  const panel = document.getElementById(panelId);
  if (!bar || !panel) return;
  const gap = parseFloat(getComputedStyle(bar).marginBottom) || 0;
  const above =
    panel.getBoundingClientRect().top -
    bar.getBoundingClientRect().bottom -
    gap;
  if (above >= 0) return;
  // Going up brings back the header that had given its place to the bar (navigation.css, data-subnav-takeover).
  const header = document.documentElement.dataset.subnavTakeover
    ? document.querySelector(".topbar")?.offsetHeight || 0
    : 0;
  window.scrollBy({ top: above - header, behavior: "instant" });
}
