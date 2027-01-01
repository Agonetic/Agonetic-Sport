import test from "node:test";
import assert from "node:assert/strict";
import { openPage } from "./support/drive-component.mjs";
import { tree } from "./support/render-tree.mjs";
import { React, defaultI18nStub } from "./support/render-component.mjs";

const LegalToc = tree({
  "i18n/I18nProvider.jsx": defaultI18nStub,
  "lucide-react": { ChevronDown: () => null },
})("components/LegalToc.jsx").default;
const items = ["first", "middle", "last"].map((id, i) => ({ id, title: id, number: i + 1 }));
const button = e => e.type === "button";
const link = e => e.type === "a";

async function contents(t, tops, y = 0) {
  const { window, mount } = openPage(t);
  const doc = window.document;
  doc.documentElement.scrollHeight = 1200;
  Object.assign(window, { scrollY: y, innerHeight: 600 });
  doc.querySelector = () => ({ getBoundingClientRect: () => ({ bottom: 40 }) });
  doc.getElementById = id => id in tops ? { getBoundingClientRect: () => ({ top: tops[id] }) } : null;
  if (!globalThis.cancelAnimationFrame) {
    globalThis.cancelAnimationFrame = () => {};
    t.after(() => delete globalThis.cancelAnimationFrame);
  }
  const view = await mount(LegalToc, { items });
  return { window, doc, view };
}

test("Escape returns focus only when closing the contents would hide the focused link", async t => {
  const { window, doc, view } = await contents(t, {});
  const trigger = { focus() { doc.activeElement = trigger; } };
  const first = { id: "first-link" };
  const list = { contains: el => el === first };
  const toggle = view.find(button);
  const ol = view.find(el => el.type === "ol");
  if (toggle.props.ref) toggle.props.ref.current = trigger;
  if (ol.props.ref) ol.props.ref.current = list;
  const escape = () => React.act(() => window.emit("keydown", { key: "Escape" }));
  await view.fire(button);
  doc.activeElement = first;
  await escape();
  assert.equal(view.find(button).props["aria-expanded"], false);
  assert.equal(doc.activeElement, trigger);
  await view.fire(button);
  doc.activeElement = doc.body;
  await escape();
  assert.equal(doc.activeElement, doc.body);
  await view.fire(button);
  assert.equal(view.find(link).props.href, "#first");
  await view.fire(link);
  assert.equal(view.find(button).props["aria-expanded"], false);
});

test("the reading line includes equality, while the page end requires a visible heading", async t => {
  const { view, window, doc } = await contents(t, { first: 20, middle: 200, last: 201 });
  const current = () => view.find(el => link(el) && el.props["aria-current"]).props.href;
  assert.equal(current(), "#middle");
  window.scrollY = 596;
  doc.getElementById = id => id === "first" ? null : { getBoundingClientRect: () => ({ top: id === "last" ? 600 : 599 }) };
  await view.render({ items: [...items] });
  assert.equal(current(), "#middle");
});
