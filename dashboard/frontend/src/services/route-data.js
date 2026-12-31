import { pages } from "../../../shared/pages.js";
import { accountsOn } from "./account-switch.js";

// The ranking page and its navigation warm-up must agree, even on a role-only link.
export const rankingTabs = ["clubs", "players", "nations"];
export const defaultRankingTab = (params) =>
  params.get("role") ? "players" : "clubs";

/** Strips internal `/loc/<lang>` proxy rewrite prefixes back to the canonical public pathname. */
export function publicPathname(pathname) {
  let clean = (pathname || "/").replace(/\/+$/, "") || "/";
  const locMatch = /^\/loc\/[a-z]{2}(\/.*)?$/.exec(clean);
  if (locMatch) {
    clean = locMatch[1] || "/";
    if (
      clean === "/home-dynamic" ||
      clean === "/home-shell" ||
      clean.startsWith("/home/")
    )
      return "/";
    const entityMatch =
      /^(\/(?:joueurs|clubs|matchs))\/(?:[ev]\/[^/]+|d|s)$/.exec(clean);
    if (entityMatch) return entityMatch[1];
    // A competition's and a nation's own static page (proxy.js): still the directory's address, never an entity.
    const listingMatch = /^(\/(?:competitions|nations))\/e\/[^/]+$/.exec(clean);
    if (listingMatch) return listingMatch[1];
    // A season of a player's matches (services/player-matches-page.js).
    if (/^\/joueurs\/matchs\/e\/[^/]+$/.test(clean)) return "/joueurs/matchs";
    // The assistant where it is closed (services/assistant-country.js).
    if (clean === "/agon/closed") return "/agon";
    // The plans of a country with an offer of its own (services/visitor-offer.js).
    if (/^\/offres\/[a-z]{2}$/.test(clean)) return "/offres";
  }
  return clean;
}
/** Extracts `{ id, season }` from an internal `/loc/<lang>/{joueurs,clubs,matchs}/e/<id>[~<season>]` segment. */
export function routeEntitySegment(pathname) {
  const clean = (pathname || "/").replace(/\/+$/, "") || "/";
  const match = /^\/loc\/[a-z]{2}\/(?:joueurs|clubs|matchs)\/e\/([^/]+)$/.exec(
    clean,
  );
  if (!match) return null;
  let decoded = match[1];
  try {
    decoded = decodeURIComponent(match[1]);
  } catch {}
  const [id = "", rawSeason = ""] = decoded.split("~");
  const season = /^\d{4}-\d{4}$/.test(rawSeason)
    ? rawSeason.replace("-", "/")
    : "";
  return id ? { id, season } : null;
}
/** Extracts `{ focus, season }` from an internal `/loc/<lang>/home/<country>[~<focus>~<season>]` segment. */
export function routeHomeSegment(pathname) {
  const clean = (pathname || "/").replace(/\/+$/, "") || "/";
  const match = /^\/loc\/[a-z]{2}\/home\/([^/]+)$/.exec(clean);
  if (!match) return null;
  let decoded = match[1];
  try {
    decoded = decodeURIComponent(match[1]);
  } catch {}
  const [, rawFocus = "", rawSeason = ""] = decoded.split("~");
  const focus = rawFocus === "europe" || rawFocus === "all" ? rawFocus : "";
  const season = /^\d{4}-\d{4}$/.test(rawSeason)
    ? rawSeason.replace("-", "/")
    : "";
  return { focus, season };
}
const routePath = (pathname) => publicPathname(pathname);
const pageRoutes = new Set([
  ...pages.map((page) => routePath(page.path)),
  "/joueurs/matchs",
]);
/**
 * Whether a URL is one of the site's pages. Any other URL shows the 404 page,
 * which reads no data and must not wait behind the data providers.
 */
export function routeExists(pathname) {
  const path = routePath(pathname);
  // The account pages exist only with accounts on (VI-38, account-switch.js); off, they are the 404 page.
  return pageRoutes.has(path) || (accountsOn() && ACCOUNT_ROUTES.has(path));
}
export const ACCOUNT_ROUTES = new Set(["/connexion", "/compte"]);
/**
 * Static pages: the legal texts (src/views/LegalPage.jsx), the withdrawal (src/views/WithdrawalPage.jsx), the Wiki (src/views/WikiPage.jsx), the plans
 * (src/views/PlansPage.jsx, not found while the paywall is off) and the assistant (src/views/AssistantPage.jsx, not found
 * while it is off), the plugins' help (src/views/PluginsPage.jsx) and the agreement given to one (src/views/AuthorizePage.jsx),
 * both not found while the MCP server is off, and a match dossier (src/views/DossierPage.jsx), as the assistant.
 * They render outside the data providers, so the server's HTML carries the whole page and nothing
 * waits for the API or the account switch.
 */
export const STATIC_PAGES = new Set([
  "/agon",
  "/autoriser",
  "/autoriser/connexion",
  "/confidentialite",
  "/conditions-utilisation",
  "/conditions-generales-de-vente",
  "/dossiers/[id]",
  "/offres",
  "/plugins",
  "/retractation",
  // The regional versions of the terms of sale (src/content/legal-regions.js).
  "/conditions-generales-de-vente/royaume-uni",
  "/conditions-generales-de-vente/etats-unis",
  "/conditions-generales-de-vente/international",
  "/wiki",
]);

/** Pages with their own readers must not download a season before mounting. */
export function routeNeedsSeason(pathname, params) {
  const path = routePath(pathname);
  if (
    [
      "/competitions",
      "/archives",
      "/classement-joueurs",
      "/power-ranking",
      "/nations",
      "/rapport",
      "/calendrier",
      "/joueurs/matchs",
      "/connexion",
      "/compte",
    ].includes(path)
  )
    return false;
  if (
    path === "/clubs" &&
    params.get("clubLeague") &&
    params.get("clubTeam") &&
    !params.get("id")
  )
    return false;
  return true;
}
