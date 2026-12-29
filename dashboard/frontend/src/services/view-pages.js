// The views with a static page of their own (proxy.js): made with the view, where the directory's page was
// drawn first and replaced under the reader's eyes (docs/FAILURE_MODES_TOOLS.md, SP-1 to SP-3).
import { readDuel } from "./duel.js";

// `example`: a view that opens on the site's example has a second page, with that example in its HTML
// (joueurs/v/transfer-example), for an address without any of these settings: one that names a player, a club or a
// price must never show the example first.
const EXAMPLE = "-example";
const VIEW_PAGES = {
  "/joueurs": {
    name: "playersView",
    views: ["finds", "compare", "transfer"],
    example: { transfer: ["joueur", "club", "prix", "vue"] },
  },
  "/clubs": { name: "clubsView", views: ["styles"] },
  "/matchs": { name: "tab", views: ["record"] },
};

/** The view of a section that an address asks for, when it has its page; "" otherwise. */
export function viewPage(section, params) {
  const page = Object.hasOwn(VIEW_PAGES, section) && VIEW_PAGES[section];
  // An archived World Cup match is named by `cdm`: a page of its own, like an id.
  if (!page || params.get("id") || params.get("cdm")) return "";
  const asked = params.get(page.name) || "",
    duel = section === "/joueurs" ? readDuel(params.get("duel")).length : 0,
    view = duel >= 2 || (duel && !asked) ? "compare" : asked;
  if (!page.views.includes(view)) return "";
  const settings = page.example?.[view];
  return settings && !settings.some((name) => params.has(name))
    ? view + EXAMPLE
    : view;
}

/** Whether a view's page is the one that holds its example, and the view it shows. */
export const examplePage = (section, page) => {
  const view = page?.endsWith(EXAMPLE) ? page.slice(0, -EXAMPLE.length) : "";
  return Object.hasOwn(VIEW_PAGES[section]?.example || {}, view) ? view : "";
};

/** The part of the address a view's page is made with. */
export const viewQuery = (section, page) => {
  const view = examplePage(section, page) || page;
  return VIEW_PAGES[section]?.views.includes(view)
    ? `${VIEW_PAGES[section].name}=${view}`
    : "";
};

export const viewsOf = (section) => VIEW_PAGES[section].views;
