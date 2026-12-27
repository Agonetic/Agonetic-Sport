import { lazy } from "react";
import { preload } from "react-dom";

/* A part of a page whose code comes in a file of its own, drawn in <Apart> (components/Apart.jsx). React keeps a skeleton
 * for 300 ms once it is shown, even when what it stands for is there, and `lazy` shows the skeleton even when the file
 * came long ago. docs/audits/2026-12-27/FAILURE_MODES_MATCH_REVEAL.md */

/** What React waits anyway: a stylesheet later than that is left to it. */
const HELD_MS = 300;
const styles = new Map();
/** Once the stylesheet is there: a part drawn before it goes back to its skeleton, and is held again. */
function styled(href) {
  if (!styles.has(href))
    styles.set(
      href,
      new Promise((done) => {
        preload(href, { as: "style" });
        // None when the page came with the stylesheet itself; read already, it will not say so again.
        const link = document.querySelector(
          `link[rel="preload"][href="${href}"]`,
        );
        if (!link || performance.getEntriesByName(link.href).length)
          return done();
        link.addEventListener("load", done);
        link.addEventListener("error", done);
        setTimeout(done, HELD_MS);
      }),
    );
  return styles.get(href);
}

/** `load`, an `import()`, that remembers what it brought (`there`) and who waits for it (`asked`). `sheets`: the
 * stylesheets the part asks for, read with it. */
export function codeOf(load, ...sheets) {
  const read = async () => {
    const there = typeof document === "undefined" ? [] : sheets.map(styled);
    const module = await load();
    await Promise.all(there);
    return (code.there = module);
  };
  const code = () => (code.asked = read());
  code.asked = null;
  return code;
}

/** What a part of `code` waits for: null as long as it asked for nothing (it is locked). A plain `import()` does not
 * say it: asked for once more, the same file is on its way. */
export const coming = (code) => code && ("asked" in code ? code.asked : code());

/** `lazy`, for a part of `code`: with its code there, it is drawn at once, without its skeleton. */
export const part = (code) =>
  lazy(() => (code.there ? { then: (drawn) => drawn(code.there) } : code()));
