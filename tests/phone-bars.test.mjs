// The bars of the phone, as Safari draws them on an iPhone (hugo, 29 December 2026).
//  B1  A fade fixed to the bottom of the screen stops where Safari's floating bar begins, and Safari shows the page below
//      it: a dark band behind the menu, a hard edge, then a bright strip of the page. The menu has its own glass and
//      shadow: nothing else is drawn under it.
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
