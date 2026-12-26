// The clubs page of a reader who saved clubs: their list takes the directory's place, and the footer stays below the
// screen (docs/audits/2026-12-26/FAILURE_MODES_CLUBS_STEADY.md). The shift itself was measured in a browser.
import test from "node:test";
import assert from "node:assert/strict";
import { compile, React, renderToStaticMarkup } from "./support/render-component.mjs";

const h = React.createElement;
globalThis.React = React;
const nothing = () => null;
/** A module of which only `own` matters: its other parts draw nothing. */
const partly = (own = {}) => new Proxy(own, { get: (known, name) => (name in known ? known[name] : name === "__esModule" ? true : nothing) });

/** The page's column, as the page draws it: opened from its HTML or from another page, with a saved club or none, on a view. */
async function column({ fromHtml, saved, view = "", club = null }) {
  const f = { manifest: { seasons: [{ id: "2026/2027" }], competitions: [] }, data: { matches: [], competitions: [], fixtures: [] }, season: "2026/2027", href: () => "/clubs", preferences: {} };
  const parts = {
    "next/navigation": { useSearchParams: () => new URLSearchParams(club || (view && { clubsView: view })) },
    "next/link": { __esModule: true, default: ({ children }) => h("a", null, children) },
    "../hooks/useStaticRender.js": { useStaticHydration: () => fromHtml, useStaticQuery: (query) => query },
    "../hooks/FootballContext.jsx": partly({ useFootball: () => f, useFootballData: () => f }),
    "../components/ResearchUI.jsx": { useHasSaved: () => saved, ResearchLists: () => h("ol", { id: "own-list" }) },
    "../components/Layout.jsx": partly({ default: ({ className, children }) => h("main", { className }, children) }),
    "../hooks/useFantasySquads.js": partly({ default: () => ({}) }),
    "../hooks/useCompactRead.js": partly({ default: () => ({}) }),
    "../hooks/useDebouncedValue.js": partly({ default: (value) => value }),
    "../components/ClubDirectoryBoard.jsx": partly({ default: () => h("div", { id: "directory" }) }),
    "../components/StandingsClubProfile.jsx": partly({ default: () => h("div", { id: "club" }) }),
  };
  const known = new Proxy(parts, { has: (own, name) => name in own || (name !== "react" && !name.startsWith("../i18n/")), get: (own, name) => own[name] ?? partly({ useResource: () => ({}), normalizeText: String, orderedCompetitions: (list) => list }) });
  const page = await compile("views/ClubsPage.jsx", known);
  return renderToStaticMarkup(h(page.default));
}

test("CS-1 the footer is held below the screen when the reader's own list takes the directory's place", async () => {
  const own = await column({ fromHtml: true, saved: true });
  assert.match(own, /^<main class="clubs-kept">.*own-list/);
  assert.match(await column({ fromHtml: true, saved: false, view: "saved" }), /^<main class="clubs-kept">.*own-list/);
  const page = await compile("server/ClubDirectoryPage.jsx", new Proxy({}, { has: (_, name) => name !== "react", get: () => partly({ default: nothing }) }));
  assert.match(renderToStaticMarkup(h(page.default)), /@media\(max-width:600px\)\{\.clubs-kept\{min-height:100vh\}\}/);
});

test("CS-2 nothing else is held: the directory, another view, a list reached from another page", async () => {
  for (const [visit, shown] of [
    [{ fromHtml: true, saved: false }, "directory"],
    [{ fromHtml: true, saved: true, view: "explore" }, "directory"],
    [{ fromHtml: false, saved: true }, "own-list"],
    [{ fromHtml: true, saved: true, club: { clubLeague: "l_v0000001", clubSeason: "2026/2027", clubTeam: "Un" } }, "club"],
  ]) {
    const html = await column(visit);
    assert.doesNotMatch(html, /clubs-kept/, JSON.stringify(visit));
    assert.ok(html.includes(shown), JSON.stringify(visit));
  }
});
