/**
 * The API's reads and image copies through the site itself, for the visitors whose network cuts the API's distribution.
 * In Russia a connection to CloudFront freezes after about 16 KB (measured on 31 December 2026 from Moscow): the page
 * came, its matches, logos and photos never did. The pages are the same files for everyone, kept at the edge with the
 * distribution's addresses in them: proxy.js marks these visitors with a cookie and a script of the head, which does
 * nothing without it, swaps the addresses in their browser. next.config.mjs sends /relay/ on to the distribution.
 *
 * Not covered: the live score's socket (AppSync, services/live-client.js). The score is still read again every 30 s.
 */
import { API_ORIGIN } from "../api-origin.js";

export const RELAY_PATH = "/relay";
export const RELAY_COOKIE = "vega.relay";
/** Countries whose networks cut the distribution. */
export const RELAY_COUNTRIES = ["RU"];

/** What the browser reads the API from: the distribution, or a local API in development. */
export const relayedOrigin = process.env.NEXT_PUBLIC_API_ORIGIN || API_ORIGIN;

/** Plain DOM and self-contained: its source is the inline script. */
function relay(origins, path, cookie) {
  if (!`; ${document.cookie};`.includes(`; ${cookie}=1;`)) return;
  const through = (value) => {
    if (typeof value !== "string" && !(value instanceof URL)) return value;
    const address = String(value),
      origin = origins.find((one) => address.startsWith(`${one}/`));
    return origin ? path + address.slice(origin.length) : value;
  };

  const read = window.fetch;
  window.fetch = (input, init) => read.call(window, through(input), init);

  // An image drawn by the page's code: React writes the attribute, the site's own code the property.
  const image = HTMLImageElement.prototype,
    write = image.setAttribute,
    src = Object.getOwnPropertyDescriptor(image, "src");
  image.setAttribute = function (name, value) {
    return write.call(this, name, name === "src" ? through(value) : value);
  };
  Object.defineProperty(image, "src", {
    configurable: true,
    enumerable: src.enumerable,
    get: src.get,
    set(value) {
      src.set.call(this, through(value));
    },
  });

  // An image of the server's HTML, as the browser reads it, and those the page asks for ahead (preload).
  const swap = (node) => {
    const name =
      node.nodeName === "IMG" ? "src" : node.nodeName === "LINK" && "href";
    const value = name && node.getAttribute(name);
    if (value && through(value) !== value)
      node.setAttribute(name, through(value));
  };
  const reader = new MutationObserver((changes) => {
    for (const { addedNodes } of changes)
      for (const node of addedNodes) {
        swap(node);
        node.querySelectorAll?.("img,link").forEach(swap);
      }
  });
  reader.observe(document, { childList: true, subtree: true });
  addEventListener("load", () => reader.disconnect());
}

export const relayScript = `(${relay})(${JSON.stringify([...new Set([relayedOrigin, API_ORIGIN])])},${JSON.stringify(RELAY_PATH)},${JSON.stringify(RELAY_COOKIE)})`;
