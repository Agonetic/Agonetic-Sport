import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import {
  applyTheme,
  readTheme,
  restoreTheme,
} from "../dashboard/frontend/src/services/local-preferences.js";

function device(t) {
  let follow;
  const store = {
    choice: "dark",
    getItem: () => store.choice,
    setItem() {
      throw new Error("quota");
    },
    removeItem() {
      throw new Error("denied");
    },
  };
  const root = {
    dataset: { theme: "dark" },
    setAttribute() {},
    removeAttribute() {},
  };
  const document = {
    documentElement: root,
    body: {},
    getElementById: () => ({ parentNode: {} }),
  };
  const system = {
    matches: false,
    addEventListener(_type, fn) {
      follow = fn;
    },
  };
  const window = {
    localStorage: store,
    matchMedia: () => system,
    dispatchEvent() {},
  };
  for (const [name, value] of Object.entries({
    window,
    document,
    localStorage: store,
    requestAnimationFrame: (fn) => fn(),
  })) {
    const old = Object.getOwnPropertyDescriptor(globalThis, name);
    Object.defineProperty(globalThis, name, { value, configurable: true });
    t.after(() =>
      old
        ? Object.defineProperty(globalThis, name, old)
        : delete globalThis[name],
    );
  }
  const layout = readFileSync(
    new URL(
      "../dashboard/frontend/app/(locale)/loc/[lang]/layout.jsx",
      import.meta.url,
    ),
    "utf8",
  );
  const script = layout.match(/const themeScript = `([\s\S]+?)`;/)[1];
  runInNewContext(script, {
    document,
    window,
    localStorage: store,
    CustomEvent,
  });
  return {
    root,
    store,
    changeSystem(light) {
      system.matches = light;
      follow();
    },
  };
}

test("a readable previous choice cannot undo a theme the browser refused to save", (t) => {
  const { root, store } = device(t);
  applyTheme("light");
  assert.equal(store.choice, "dark");
  assert.equal(readTheme(), "light");
  root.dataset.theme = "dark";
  assert.equal(restoreTheme(), "light");
  assert.equal(root.dataset.theme, "light");
  store.choice = "system"; // another tab
  assert.equal(restoreTheme(), "dark");
  store.setItem = (_, next) => {
    store.choice = next;
  };
  applyTheme("dark");
  store.choice = "light";
  assert.equal(restoreTheme(), "light");
  store.choice = null;
  assert.equal(readTheme(), null);
});

test("system changes follow an unsaved reset, even with an older explicit dark theme", (t) => {
  const { root, changeSystem } = device(t);
  applyTheme(null);
  changeSystem(true);
  assert.equal(root.dataset.theme, "light");
  assert.equal(readTheme(), null);
  assert.equal(restoreTheme(), "light");
  applyTheme("light");
  changeSystem(false);
  assert.equal(root.dataset.theme, "light");
});

test("a system change observes a new stored choice before the old value is saved again", (t) => {
  const { root, store, changeSystem } = device(t);
  applyTheme("light");
  store.choice = "system";
  changeSystem(true);
  assert.equal(root.dataset.theme, "light");
  store.choice = "dark";
  assert.equal(restoreTheme(), "dark");
});
