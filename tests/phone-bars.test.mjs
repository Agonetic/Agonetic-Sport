// The bars of the phone, as Safari draws them on an iPhone (hugo, 29 December 2026).
//  B1  A fade fixed to the bottom of the screen stops where Safari's floating bar begins, and Safari shows the page below
//      it: a dark band behind the menu, a hard edge, then a bright strip of the page. The menu has its own glass and
//      shadow: nothing else is drawn under it.
//  B2  The same edge cuts the shadow of a bar that floats near the bottom (measured on his iPhone once B1 was online: the
//      band was lighter, still there). Under the menu and the consent bar, a shadow ends before the edge.
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import path from "node:path";
import test from "node:test";
import { root } from "./support/render-component.mjs";

test("B1: no fade is fixed under the phone's menu", async () => {
  const css = await fs.readFile(path.join(root, "dashboard/frontend/src/app-shell.css"), "utf8");
  const fixed = [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].filter(([, , rule]) => /position: fixed/.test(rule) && /[\s;]bottom: 0/.test(rule));
  assert.deepEqual(fixed.filter(([, , rule]) => /gradient/.test(rule)).map(([, selector]) => selector.trim()), []);
  assert.match(css, /\.tabbar \{\s+isolation: isolate;\s+background: var\(--glass\);/);
});

/** How far below its box a shadow is drawn: offset + blur + spread, for the outer ones. */
const reach = (shadow) =>
  Math.max(
    ...shadow
      .replace(/rgb\([^)]*\)|var\([^)]*\)/g, "")
      .split(",")
      .filter((part) => part.trim() && !/inset/.test(part))
      .map((part) => {
        const [, y = 0, blur = 0, spread = 0] = part.trim().split(/\s+/).map((size) => parseFloat(size) || 0);
        return y + blur + spread;
      }),
  );

test("B2: the shadow of a bar at the bottom ends before the edge", async () => {
  const read = (file) => fs.readFile(path.join(root, "dashboard/frontend/src", file), "utf8");
  const shell = await read("app-shell.css");
  const [, menu] = shell.match(/\.tabbar \{\s+isolation: isolate;([^}]*)\}/);
  assert.match(menu, /var\(--tabbar-shadow\);/);
  assert.doesNotMatch(menu, /var\(--glass-shadow\)/);
  const [, gap] = shell.match(/bottom: max\(env\(safe-area-inset-bottom, 0px\), (\d+)px\)/);
  const themes = [...shell.matchAll(/--tabbar-shadow: ([^;]*);/g)].map(([, shadow]) => shadow);
  assert.equal(themes.length, 2, "dark and light");
  for (const shadow of themes) assert.ok(reach(shadow) > 0 && reach(shadow) <= gap, `${shadow} goes past ${gap}px`);

  const [, consent] = (await read("consent.css")).split("@media (max-width: 640px)").at(-1).match(/\.consent \{([^}]*)\}/);
  const [, under] = consent.match(/bottom: calc\((\d+)px/);
  const [, shadow] = consent.match(/box-shadow:([^;]*);/) || [];
  assert.ok(shadow && !/shadow-overlay/.test(shadow) && reach(shadow) <= under, `${shadow} goes past ${under}px`);
});
