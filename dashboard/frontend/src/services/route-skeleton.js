/**
 * Routes that open on a skeleton of their own shape instead of the logo.
 * `needsId`: only the item page (`?id=`) has that shape; the directory keeps the logo, or shows `directory` (the
 * calendar, § 88, under /matchs) unless the address names one of `unless` (an archived World Cup match, `cdm`).
 * `idKind`: the item page (`?id=`) has a shape of its own, the directory `kind` (the players, § 87).
 * The head script (app/layout.jsx) and LoadingPage both read this table.
 */
export const ROUTE_SKELETONS = {
  // The home: "/" without its slash (§ 84).
  "": { kind: "home", needsId: false },
  "/clubs": { kind: "club", needsId: true },
  "/competitions": { kind: "competition", needsId: false },
  "/matchs": {
    kind: "match",
    needsId: true,
    directory: "calendar",
    unless: ["cdm"],
  },
  "/nations": { kind: "nation", needsId: true },
  // § 87: the Ballon d'Or, the Power Ranking, the players' directory and a player's page.
  "/classement-joueurs": { kind: "ballon", needsId: false },
  "/power-ranking": { kind: "power", needsId: false },
  "/joueurs": { kind: "players", needsId: false, idKind: "player" },
};

/** The skeleton kind of a location, or "" when the route keeps the logo. */
export function routeSkeleton(pathname, search = "") {
  let clean = String(pathname || "").replace(/\/+$/, "");
  const locMatch = /^\/loc\/[a-z]{2}(\/.*)?$/.exec(clean);
  if (locMatch) {
    clean = locMatch[1] || "";
    if (clean === "/home-dynamic" || clean.startsWith("/home/")) clean = "";
    const entityMatch = /^(\/(?:joueurs|clubs|matchs))\/(?:e\/[^/]+|d)$/.exec(
      clean,
    );
    if (entityMatch) clean = entityMatch[1];
  }
  const route = ROUTE_SKELETONS[clean];
  if (!route) return "";
  const params = new URLSearchParams(search),
    hasId = params.has("id");
  if (route.needsId && !hasId)
    return route.directory &&
      !(route.unless || []).some((name) => params.has(name))
      ? route.directory
      : "";
  return hasId && route.idKind ? route.idKind : route.kind;
}

/** Sets `html[data-route-skeleton]` before the first paint. */
export const routeSkeletonScript = `try{var r=${JSON.stringify(ROUTE_SKELETONS)}[location.pathname.replace(/\\/$/,"")],p=new URLSearchParams(location.search),h=p.has("id"),k=!r?"":!r.needsId||h?(h&&r.idKind)||r.kind:r.directory&&!(r.unless||[]).some(function(n){return p.has(n)})?r.directory:"";k?document.documentElement.setAttribute("data-route-skeleton",k):document.documentElement.removeAttribute("data-route-skeleton")}catch{}`;

/**
 * The page takes its place as soon as its HTML is read. React's server sends the skeleton, then the page in a hidden part
 * of the body, and a script that swaps them: 300 ms after the time it keeps in `$RT`, that of the last frame drawn. Here
 * `$RT` is always long past, so the swap is made at once. Without `$RT` (another React), nothing changes.
 * docs/audits/2026-12-27/FAILURE_MODES_HOME_FIRST.md
 */
export const pageShownScript =
  'try{Object.defineProperty(window,"$RT",{get:function(){return-1e4},set:function(){}})}catch{}';
