"use client";
import { useEffect, useRef } from "react";
import { useRouter } from "next/navigation";
import { useFootball } from "../hooks/FootballContext.jsx";
import {
  actorIntent,
  createIntentScheduler,
  matchIntent,
  prefetchNavigationIntent,
  routePrefetchTarget,
} from "../services/navigation-prefetch.js";
import {
  loadPlayerProfile,
  readCodeAhead,
  readOpenedActor,
  readOpenedMatchCode,
} from "../services/page-code.js";
import {
  publicPathname,
  rankingTabs,
  defaultRankingTab,
} from "../services/route-data.js";

const MAX_PREFETCHED_ROUTES = 96;
const HOVER_DELAY_MS = 100;
const SCROLL_QUIET_MS = 250;
/** The lists, and the page opened from them. */
const LISTS = {
  "/": "match",
  "/matchs": "match",
  "/joueurs": "player",
  "/classement-joueurs": "player",
  "/clubs": "club",
};
const KINDS = { m: "match", p: "player", t: "club" };
/** So many links of one kind on the screen are a list: a squad, a league's matches. */
const LIST_LINKS = 6;

/** The kind of page a visitor who looks through this one may open next, or undefined. */
function nextKind() {
  const path = publicPathname(location.pathname);
  const params = new URLSearchParams(location.search);
  if (path === "/power-ranking") {
    const value = params.get("tab");
    const tab = rankingTabs.includes(value) ? value : defaultRankingTab(params);
    if (tab === "nations") return;
    return tab === "players" ? "player" : "club";
  }
  if (LISTS[path] && !params.has("id")) return LISTS[path];
  const seen = {};
  for (const link of document.querySelectorAll("main a[href*='id=']")) {
    const [, letter] =
      /\/(?:joueurs|clubs|matchs)\/?\?(?:.*&)?id=([mpt])_/.exec(
        link.getAttribute("href"),
      ) || [];
    if (!letter) continue;
    const { width, top, bottom } = link.getBoundingClientRect();
    if (!width || bottom < 0 || top > window.innerHeight) continue;
    seen[letter] = (seen[letter] || 0) + 1;
    if (seen[letter] === LIST_LINKS) return KINDS[letter];
  }
}

const linkOf = (event) => {
  if (
    event.altKey ||
    event.ctrlKey ||
    event.metaKey ||
    event.shiftKey ||
    event.defaultPrevented
  )
    return null;
  const link = event.target?.closest?.("a[href]");
  if (
    !link ||
    link.hasAttribute("download") ||
    (link.target && link.target !== "_self")
  )
    return null;
  return link;
};

export default function NavigationPrefetch() {
  const football = useFootball();
  const router = useRouter();
  const footballRef = useRef(football);
  const routerRef = useRef(router);
  footballRef.current = football;
  routerRef.current = router;
  // The code of a match, a player or a club: with its data once its link is opened, and ahead of it for a visitor who
  // scrolls through a list of them. Someone who only reads the first screen, saves data or is on a slow network
  // downloads nothing.
  useEffect(() => {
    let quiet,
      turn = 0,
      moved,
      letGo;
    const read = new Set();
    // A finger or a key may be opening another page: that page's files come first.
    const hold = () => {
      clearTimeout(quiet);
      turn++;
    };
    const onClick = (event) => {
      hold();
      const link = linkOf(event);
      if (!link) return;
      letGo?.();
      letGo = undefined;
      const { searchParams } = new URL(link.href);
      const here = [link.href, location.href, footballRef.current];
      // After the router's own request, which draws the page's skeleton.
      if (matchIntent(...here)) {
        const tab = searchParams.get("tab");
        setTimeout(() => readOpenedMatchCode(tab));
        return;
      }
      const intent = actorIntent(...here);
      if (!intent) return;
      const view = searchParams.get(`${intent.kind}View`) || "overview";
      const opening = setTimeout(() => {
        letGo = readOpenedActor(intent, view === "overview");
      });
      letGo = () => clearTimeout(opening);
    };
    const readAhead = async () => {
      const { saveData, effectiveType } = navigator.connection || {};
      if (saveData || /[23]g$/.test(effectiveType || "")) return;
      const kind = nextKind();
      if (!kind || read.has(kind)) return;
      const mine = turn;
      if (await readCodeAhead(kind, () => turn === mine)) read.add(kind);
    };
    const onScroll = () => {
      hold();
      // The router brings a page it opens to its top: only the visitor moves one down, and back up.
      if (window.scrollY > 0) moved = location.href;
      if (document.readyState === "complete" && moved === location.href)
        quiet = setTimeout(readAhead, SCROLL_QUIET_MS);
    };
    document.addEventListener("pointerdown", hold, true);
    document.addEventListener("click", onClick, true);
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      hold();
      letGo?.();
      document.removeEventListener("pointerdown", hold, true);
      document.removeEventListener("click", onClick, true);
      window.removeEventListener("scroll", onScroll);
    };
  }, []);
  useEffect(() => {
    const connection = navigator.connection;
    if (
      connection?.saveData ||
      /(^|-)2g$/.test(connection?.effectiveType || "")
    )
      return;
    const scheduler = createIntentScheduler(prefetchNavigationIntent, {
      limit: 1,
      maxQueued: 1,
    });
    // A tab change or a new search can remove the link under the pointer without a
    // pointerout. Holding that link would keep its whole old list alive.
    const entries = new WeakMap();
    const pending = new Set();
    const prefetchedRoutes = new Set();
    let pressed = new WeakSet();
    const prefetchRoute = (href) => {
      const target = routePrefetchTarget(href, location.href);
      if (!target || prefetchedRoutes.has(target)) return;
      if (prefetchedRoutes.size >= MAX_PREFETCHED_ROUTES)
        prefetchedRoutes.delete(prefetchedRoutes.values().next().value);
      prefetchedRoutes.add(target);
      try {
        routerRef.current?.prefetch?.(target);
      } catch {}
      // The player's shell leaves his profile to its loader.
      if (/^\/joueurs\/?\?.*\bid=p_/.test(target))
        void loadPlayerProfile().catch(() => {});
    };
    const dataIntentOf = (link) =>
      actorIntent(link.href, location.href, footballRef.current) ||
      matchIntent(link.href, location.href, footballRef.current);
    const cancel = (link) => {
      const entry = entries.get(link);
      if (!entry) return;
      if (pending.delete(entry.timer)) clearTimeout(entry.timer);
      if (!pressed.has(link) && entry.intent)
        scheduler.cancel(entry.intent.key);
      entries.delete(link);
    };
    const onPointerDown = (event) => {
      const link = linkOf(event);
      if (!link) return;
      pressed = new WeakSet([link]);
      // Fire both route & entity data prefetch on pointerdown (~80-150ms ahead of click/tap). A finger only its
      // data: it may be starting a scroll, and the route brings the page's code (up to 210 KB for a player).
      if (event.pointerType !== "touch") prefetchRoute(link.href);
      const intent = dataIntentOf(link);
      if (intent) scheduler.add(intent, { pressed: true });
    };
    const enter = (event) => {
      const link = linkOf(event);
      if (
        !link ||
        link.contains(event.relatedTarget) ||
        event.pointerType === "touch" ||
        // The focus a tap leaves on its link.
        (event.type === "focusin" && pressed.has(link))
      )
        return;
      const routeTarget = routePrefetchTarget(link.href, location.href);
      const intent = dataIntentOf(link);
      if (!routeTarget && !intent) return;
      cancel(link);
      const entry = { intent };
      entries.set(link, entry);
      const run = () => {
        pending.delete(entry.timer);
        entry.timer = undefined;
        if (routeTarget) prefetchRoute(link.href);
        if (intent) scheduler.add(intent);
      };
      if (event.type === "focusin") run();
      else {
        entry.timer = setTimeout(run, HOVER_DELAY_MS);
        pending.add(entry.timer);
      }
    };
    const leave = (event) => {
      const link = event.target?.closest?.("a[href]");
      if (link && !link.contains(event.relatedTarget)) cancel(link);
    };
    document.addEventListener("pointerdown", onPointerDown, true);
    document.addEventListener("pointerover", enter);
    document.addEventListener("pointerout", leave);
    document.addEventListener("focusin", enter);
    document.addEventListener("focusout", leave);
    return () => {
      for (const timer of pending) clearTimeout(timer);
      scheduler.stop();
      document.removeEventListener("pointerdown", onPointerDown, true);
      document.removeEventListener("pointerover", enter);
      document.removeEventListener("pointerout", leave);
      document.removeEventListener("focusin", enter);
      document.removeEventListener("focusout", leave);
    };
  }, []);
  return null;
}
