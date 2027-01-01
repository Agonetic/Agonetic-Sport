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
 * Reveal the match and player together in the first wide home frame.
 * An overdue timer may run after that frame and show only placeholders.
 * Keep the immediate task elsewhere. With the cards stacked (home.css),
 * moving both into the paint callback adds work to the first phone frame.
 * See docs/audits/2026-12-27/FAILURE_MODES_HOME_FIRST.md.
 */
function revealPage() {
  // A saved week with a player or weekly figure hints that the two cards
  // belong in the same wide frame. Filtered weeks have no such hint.
  const cards = document.head?.querySelector(
    'link[rel="expect"][href="#home-first-cards"]',
  );
  if (cards && window.matchMedia?.(cards.media).matches) {
    // Let the header paint if the stream stops before the marker.
    setTimeout(() => {
      if (
        document.readyState === "loading" &&
        !document.getElementById("home-first-cards")
      )
        cards.remove();
    }, 100);
  }
  let drawn = false;
  let waiting = false;
  // A tab can become hidden between scheduling and painting. Its frame
  // then pauses. Drain the pending pairs with React's own release function,
  // which empties this same queue before the frame can run again.
  function hidden() {
    if (
      document.visibilityState === "hidden" &&
      Array.isArray(window.$RB) &&
      window.$RB.length &&
      typeof window.$RV === "function"
    )
      window.$RV(window.$RB);
  }
  try {
    Object.defineProperty(window, "$RT", {
      get() {
        if (
          drawn ||
          document.visibilityState !== "visible" ||
          document.documentElement.dataset.routeSkeleton !== "home" ||
          window.matchMedia?.("(max-width: 979px)").matches !== false ||
          !Array.isArray(window.$RB) ||
          typeof window.$RV !== "function"
        )
          return -1e4;
        waiting = true;
        document.addEventListener("visibilitychange", hidden);
        return undefined;
      },
      set() {
        drawn = true;
        if (waiting) {
          waiting = false;
          document.removeEventListener("visibilitychange", hidden);
        }
      },
    });
  } catch {}
}

export const pageShownScript = `(${revealPage})()`;
