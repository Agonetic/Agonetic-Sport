"use client";
import React, {
  cloneElement,
  createContext,
  isValidElement,
  startTransition,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";

/* A page opened from another shows its skeleton (app/(locale)/loc/[lang]/loading.jsx) until its code is there. React
 * then prepares the page, but keeps it behind the skeleton until that one has been on screen for 300 ms. A draw that is
 * asked for is not kept, and that boundary is the router's: so the page says that it is being prepared (usePageThere),
 * and it is asked for from above the router, once. docs/audits/2026-12-27/FAILURE_MODES_PAGE_DRAW.md */

const HELD_MS = 300;
const Draw = createContext(null);

/** Around the router's pages. */
export default function PageDraw({ children }) {
  const [turn, setTurn] = useState(0);
  // `shown`: since when a skeleton waits for its page, 0 without one.
  const [wait] = useState(() => ({ shown: 0, setTurn }));
  // The same page in a new element: React looks below the router again for that only.
  const page = useMemo(
    () => (isValidElement(children) ? cloneElement(children) : children),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [children, turn],
  );
  return <Draw.Provider value={wait}>{page}</Draw.Provider>;
}

/** For the skeleton of the pages, while it is on screen. */
export function usePageWait() {
  const wait = useContext(Draw);
  useEffect(() => {
    if (!wait) return;
    wait.shown = performance.now();
    return () => {
      wait.shown = 0;
    };
  }, [wait]);
}

/** For the frame of the pages (Layout.jsx): React prepares it, so its code is there. Once for each skeleton: what still
 * misses then is left to React, and so is a skeleton that it no longer keeps. A transition, like the draws that the
 * router and React make: a tap or a letter typed meanwhile goes first. */
export function usePageThere() {
  const wait = useContext(Draw);
  if (!wait?.shown) return;
  const kept = performance.now() - wait.shown < HELD_MS;
  wait.shown = 0;
  if (kept)
    queueMicrotask(() =>
      startTransition(() => wait.setTurn((turn) => turn + 1)),
    );
}
