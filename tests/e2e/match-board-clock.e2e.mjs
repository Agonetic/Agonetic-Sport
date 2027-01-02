// PLAYWRIGHT_CORE=… node tests/e2e/match-board-clock.e2e.mjs [origin] [output] [match id]
// Stoppage time can produce a fractional last minute. A range input rounds down to the
// nearest step, so test the real keyboard path, including the browser's own rounding.
import assert from "node:assert/strict";
import { onScreens } from "./support/analysis-page.mjs";

const [
  ,
  ,
  root = "http://127.0.0.1:3303",
  out = "dashboard/outputs/match-board-clock",
  id = "m_2ATpSk",
] = process.argv;

const misplaced = [];
await onScreens(root, out, async ({ page, open, name }) => {
  // Capture the first layout, before ResizeObserver can hide a misplaced playhead.
  await page.addInitScript(() => {
    const mounted = new MutationObserver(() => {
      const input = document.querySelector(
        'input[type="range"][aria-label="Minute"]',
      );
      const track = input?.parentElement;
      if (!track?.clientWidth || input.value !== input.max) return;
      const marker = input.previousElementSibling.getBoundingClientRect();
      window.firstMinuteGap =
        track.getBoundingClientRect().right - marker.right;
      mounted.disconnect();
    });
    mounted.observe(document, { childList: true, subtree: true });
  });
  await page.route("**/*", (request) =>
    new URL(request.request().url()).origin === new URL(root).origin
      ? request.continue()
      : request.abort(),
  );
  await open("/matchs", { id, view: "board" });
  const slider = page.getByRole("slider", { name: "Minute" });
  const end = page.getByText("Fin du match", { exact: true });
  await slider.waitFor();
  await end.waitFor();
  const gap = await page.evaluate(() => window.firstMinuteGap);
  if (!(gap >= 0 && gap <= 8)) misplaced.push({ name, gap });
  const score = () => slider.getAttribute("aria-valuetext");
  const final = await score();
  await slider.press("Home");
  assert.match(await score(), /^0′, /, name);
  assert.equal(await end.isVisible(), false, name);
  await slider.press("End");
  assert.equal(await end.isVisible(), true, `${name} must reach full time`);
  assert.equal(await score(), final, name);
  assert.equal(
    await slider.inputValue(),
    await slider.getAttribute("max"),
    name,
  );
});
assert.deepEqual(
  misplaced,
  [],
  "First full-time marker off the end of its track",
);
