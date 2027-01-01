import assert from "node:assert/strict";
import test from "node:test";
import { React, compile, src } from "./support/render-component.mjs";
import { mount } from "./support/render-tree.mjs";

const { default: FormBars } = await compile("components/FormBars.jsx", {
  "next/link": "a",
  "./UI.jsx": { Media: () => null },
  "../hooks/FootballContext.jsx": { useFootballData: () => ({}) },
  "../hooks/useBoxWidth.js": (await src("hooks/useBoxWidth.js")).default,
  "../services/grades.js": await src("services/grades.js"),
});

test("form bars measure the mounted box even without resize events", async (t) => {
  const prior = Object.getOwnPropertyDescriptor(globalThis, "ResizeObserver");
  t.after(() =>
    prior
      ? Object.defineProperty(globalThis, "ResizeObserver", prior)
      : delete globalThis.ResizeObserver,
  );
  delete globalThis.ResizeObserver;
  const { render, act } = await mount(t);
  const create = document.createElement;
  let width = 560;
  document.createElement = (name) => ({
    ...create(name),
    get clientWidth() {
      return width;
    },
    clientHeight: 150,
  });
  let box;
  document.createElementNS = (_, name) => ({
    ...create(name),
    setAttribute(key, value) {
      if (name === "svg" && key === "viewBox") box = value;
    },
  });
  await render(React.createElement(FormBars, { items: [], ariaLabel: "Form" }));
  assert.equal(box, "0 0 560 150");

  let resize;
  globalThis.ResizeObserver = class {
    constructor(read) {
      resize = read;
    }
    observe() {}
    disconnect() {
      resize = null;
    }
  };
  width = 0;
  await render(
    React.createElement(FormBars, {
      key: "after",
      items: [],
      ariaLabel: "Form",
    }),
  );
  assert.equal(box, "0 0 1000 150");
  width = 559;
  await act(() => resize());
  assert.equal(box, "0 0 559 132");
  width = 0;
  await act(() => resize());
  assert.equal(box, "0 0 559 132");
  await render(null);
  assert.equal(resize, null);
});
