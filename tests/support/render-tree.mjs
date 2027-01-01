// Loads a source of the site with everything it imports, as it is: only what is stubbed is replaced. For the tests that
// follow one component through its helpers; render-component.mjs isolates one from them.
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { compileSource, requireLocal } from "./compile.mjs";
import { React, root } from "./render-component.mjs";

const src = path.join(root, "dashboard/frontend/src");

// A CSS module: every class name is its key (Babel's interop reads `default`, not `__esModule`).
export const css = new Proxy(
  {},
  {
    get: (_, key) =>
      key === "__esModule" ? false : key === "default" ? css : String(key),
  },
);

/** `stubs` by path in dashboard/frontend/src or by package name. `from` overrides only a particular
 * file's own imports, by exact specifier. Other files in the tree still get the real dependency. */
export function tree(stubs = {}, { from, fallback } = {}) {
  const loaded = new Map();
  const load = (file) => {
    const name = path.relative(src, file);
    if (name in stubs) return stubs[name];
    if (file.endsWith(".css")) return css;
    if (file.endsWith(".json"))
      return JSON.parse(fs.readFileSync(file, "utf8"));
    if (loaded.has(file)) return loaded.get(file).exports;
    const mod = { exports: {} };
    loaded.set(file, mod);
    const code = compileSource(fs.readFileSync(file, "utf8"), file);
    const own = from?.[name.replaceAll(path.sep, "/")];
    const wantedBy = (wanted) => {
      if (own && Object.hasOwn(own, wanted)) return own[wanted];
      if (wanted in stubs) return stubs[wanted];
      return fallback?.(wanted) ?? (wanted.startsWith(".")
        ? load(path.resolve(path.dirname(file), wanted))
        : requireLocal(wanted));
    };
    vm.runInThisContext(
      `(function(require,module,exports,process,React,later){${code.replace(/\bimport\(/g, "later(")}\n})`,
      { filename: file },
    )(
      wantedBy,
      mod,
      mod.exports,
      process,
      React, // Next's own compiler needs no import of it to draw
      async (wanted) => wantedBy(wanted), // import()
    );
    return mod.exports;
  };
  return (file) => load(path.join(src, file));
}

/** Draws on a real React root, for effects and clicks: a document that takes what React writes and keeps nothing. */
export async function mount(t) {
  const { window, document, element } = renderHost();
  const before = ["window", "document", "IS_REACT_ACT_ENVIRONMENT"].map(
    (name) => [name, Object.getOwnPropertyDescriptor(globalThis, name)],
  );
  Object.assign(globalThis, {
    window,
    document,
    IS_REACT_ACT_ENVIRONMENT: true,
  });
  const page = requireLocal("react-dom/client").createRoot(element("div"));
  const act = (work) => React.act(async () => void (await work()));
  t.after(async () => {
    await act(() => page.unmount());
    for (const [name, was] of before)
      was
        ? Object.defineProperty(globalThis, name, was)
        : delete globalThis[name];
  });
  return { act, render: (drawing) => act(() => page.render(drawing)) };
}

/** The tab tests exercise a browser without selectors, namespaced elements or window timers. */
export function renderHost({ minimal = false } = {}) {
  const deaf = { addEventListener() {}, removeEventListener() {} };
  const document = { ...deaf, nodeType: 9, activeElement: null };
  const element = (name) => ({
    ...deaf,
    nodeType: 1,
    nodeName: name.toUpperCase(),
    tagName: name.toUpperCase(),
    ownerDocument: document,
    namespaceURI: "http://www.w3.org/1999/xhtml",
    style: {},
    setAttribute() {},
    removeAttribute() {},
    appendChild() {},
    insertBefore() {},
    removeChild() {},
    getRootNode: () => document,
    ...(!minimal && { querySelector: () => null }),
  });
  document.createElement = element;
  if (!minimal) document.createElementNS = (_, name) => element(name);
  document.createTextNode = () => ({ ...element("#text"), nodeType: 3 });
  document.documentElement = element("html");
  document.body = element("body");
  const window = {
    ...deaf,
    document,
    HTMLIFrameElement: class {},
    HTMLElement: class {},
    location: new URL("https://site.test/"),
  };
  if (!minimal) Object.assign(window, {
    setTimeout: (...args) => setTimeout(...args),
    clearTimeout: (...args) => clearTimeout(...args),
    setInterval: (...args) => setInterval(...args),
    clearInterval: (...args) => clearInterval(...args),
  });
  document.defaultView = window;
  return { window, document, element };
}
