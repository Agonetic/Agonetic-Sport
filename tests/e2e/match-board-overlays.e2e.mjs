// Run offline with PLAYWRIGHT_CORE=... CHROME_PATH=... node --test tests/e2e/match-board-overlays.e2e.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { board } from "../support/match-board.mjs";
import { React, renderToStaticMarkup } from "../support/render-component.mjs";

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || "playwright-core");
const css = readFileSync(new URL("../../dashboard/frontend/src/components/MatchBoard.module.css", import.meta.url), "utf8")
  .replace(/:global\(([^)]+)\)/g, "$1");

for (const width of [630, 340]) {
  test("Board " + width + "px puts the player and shot on the ball at release", async (t) => {
    const { view } = await board(t, { width });
    const pitch = view.find((e) => e.type?.name === "Pitch");
    // Match shots count y from the bottom. The ball follows pitch coordinates from the top.
    const shot = { id: "s", side: "home", kind: "shot", from: { x: 4, y: 64 }, to: { x: 100, y: 34 }, xg: 0.2 };
    const elevens = { home: [{ slot: 0, player: { id: "p", name: "P" } }], away: [] };
    const track = { end: 90, legs: [{ side: "home", at: 10, from: { x: 4, y: 4 }, to: shot.to, kind: "shot", player: "p" }] };
    const markup = renderToStaticMarkup(React.createElement(pitch.type, { ...pitch.props, elevens, shots: [shot], track, now: 10 }));
    const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH });
    t.after(() => browser.close());
    const page = await browser.newPage({ viewport: { width, height: 900 }, reducedMotion: "reduce" });
    await page.route("**/*", (request) => request.abort());
    await page.setContent('<style>body{margin:0}' + css + '</style><div class="root" style="display:block"><div class="tile field" style="padding:0">' + markup + "</div></div>");
    const points = await page.evaluate(() => {
      const centre = (selector) => {
        const r = document.querySelector(selector).getBoundingClientRect();
        return [r.x + r.width / 2, r.y + r.height / 2];
      };
      return { ball: centre(".theBall"), shot: centre(".shot"), player: centre(".player-avatar") };
    });
    for (const point of [points.shot, points.player])
      assert.ok(Math.hypot(points.ball[0] - point[0], points.ball[1] - point[1]) < 0.1, JSON.stringify(points));
  });
}
