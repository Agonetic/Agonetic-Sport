// Safari gives a tapped button no focus: the block around it that can hold it has it instead, <main tabindex="-1"> or a
// tab's panel. A closed dialog gave the focus back to that block, and the page stayed framed in blue (iPhone, 28 December 2026).
//  D1  A dialog opened by a tap leaves the focus nowhere once closed.
//  D2  Opened from a control (keyboard, or a browser that focuses what is clicked), the control has the focus again.
import assert from "node:assert/strict";
import test from "node:test";
import { compile, React, src } from "./support/render-component.mjs";

/** A page where one element holds the focus, and a dialog that gives it back when closed, as browsers do. */
function pageWith(t, name, blocks) {
  const before = globalThis.document;
  const document = { body: { style: {} } };
  const held = {
    name, isConnected: true,
    matches: (selector) => blocks.some((block) => selector.split(",").includes(block)),
    focus: () => (document.activeElement = held),
    blur: () => (document.activeElement = document.body),
  };
  document.activeElement = held;
  let previous = null;
  const dialog = {
    showModal() {
      previous = document.activeElement;
      document.activeElement = dialog;
    },
    close: () => (document.activeElement = previous),
  };
  globalThis.document = document;
  t.after(() => (globalThis.document = before));
  return { document, held, dialog };
}

/** Opens and closes the site's pop-up on that page. */
async function openAndClose(dialog) {
  const effects = [];
  const none = () => null;
  const { Modal } = await compile("components/UI.jsx", {
    react: { ...React, default: React, useRef: () => ({ current: dialog }), useEffect: (run) => effects.push(run) },
    "./Icon.jsx": { __esModule: true, default: none },
    "./PhoneFold.jsx": { useCardFold: none },
    "../hooks/useImageIntent.js": { __esModule: true, default: none },
    "./ApiImage.jsx": { __esModule: true, default: none },
    "./DirectMediaImage.jsx": { __esModule: true, default: none },
    "../services/resolved-media.js": await src("services/resolved-media.js"),
    "../services/dialog-opener.js": await src("services/dialog-opener.js"),
    "../services/grades.js": await src("services/grades.js"),
    "../services/format.js": await src("services/format.js"),
  });
  Modal({ title: "Un joueur", onClose: none });
  const close = effects[0]();
  close();
  await Promise.resolve();
}

for (const [name, block] of [["the page", "main"], ["a tab's panel", "[role=tabpanel]"]])
  test(`D1: a dialog opened by a tap does not frame ${name} once closed`, async (t) => {
    const { document, dialog } = pageWith(t, name, [block]);
    await openAndClose(dialog);
    assert.equal(document.activeElement, document.body);
  });

test("D2: the control that opened the dialog has the focus again", async (t) => {
  const { document, held, dialog } = pageWith(t, "a button", ["button"]);
  await openAndClose(dialog);
  assert.equal(document.activeElement, held);
});
