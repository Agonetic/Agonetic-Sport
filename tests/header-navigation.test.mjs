import test from "node:test";
import assert from "node:assert/strict";
import { tree } from "./support/render-tree.mjs";
import { defaultI18nStub, React } from "./support/render-component.mjs";
import { openPage } from "./support/drive-component.mjs";

const load = tree({
  "i18n/I18nProvider.jsx": defaultI18nStub,
  "components/UI.jsx": { Media: () => null },
  "next/link": () => null,
  "hooks/usePhoneTab.js": {},
  "lucide-react": {},
});
const { HeaderMenus } = load("components/SiteNavigation.jsx");
const { useSecondaryNavTakeover } = load("hooks/useSecondaryNavTakeover.js");

for (const pointerType of ["touch", "mouse"]) {
  test("Escape focuses the latest menu after a " + pointerType + " switch", async t => {
    const page = openPage(t), focused = [];
    const menu = await page.mount(HeaderMenus, { path: "/", href: v => v });
    const buttons = () => menu.all(e => e.type === "button");
    const panels = () => menu.all(e => e.props.className?.split(" ")[0] === "nav-menu");
    buttons().forEach((button, i) => button.props.ref({ focus: () => focused.push(i) }));
    const open = i => React.act(() => {
      panels()[i].props.onPointerEnter({ pointerType });
      if (pointerType === "touch") buttons()[i].props.onClick();
    });
    await open(0);
    assert.ok(buttons()[0].props["aria-expanded"]);
    await open(1);
    assert.ok(buttons()[1].props["aria-expanded"]);
    await React.act(() => { document.emit("keydown", { key: "Escape" }); });
    assert.ok(buttons().every(b => !b.props["aria-expanded"]));
    assert.deepEqual(focused, [1]);
  });
}

test("a departing header cannot schedule a secondary bar update on its replacement", async t => {
  const page = openPage(t), render = page.place(), frames = new Map();
  let next = 0;
  Object.assign(window, { matchMedia: () => ({ matches: true, addEventListener() {}, removeEventListener() {} }) });
  document.getElementById = () => null;
  document.documentElement.dataset = {};
  const framesBefore = [globalThis.requestAnimationFrame, globalThis.cancelAnimationFrame];
  globalThis.requestAnimationFrame = f => { frames.set(++next, f); return next; };
  globalThis.cancelAnimationFrame = id => frames.delete(id);
  t.after(() => { [globalThis.requestAnimationFrame, globalThis.cancelAnimationFrame] = framesBefore; });
  const header = { current: document.createElement("header") };
  function Page() { useSecondaryNavTakeover(header, "/clubs/"); return null; }
  await render(React.createElement(Page));
  header.current.emit("focusout");
  assert.equal(frames.size, 1);
  await render(null);
  assert.equal(frames.size, 0);
  header.current.emit("focusout");
  assert.equal(frames.size, 0);
});
