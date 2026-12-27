"use client";
import { useEffect, useLayoutEffect, useRef } from "react";
import { useSearchParams } from "next/navigation";
import { opensFromList, pageIdentity } from "../services/back-navigation.js";

/**
 * An item opened from its own list by a link (a nation, an archive's match) starts at the top of its page. For the router
 * it is the same page with another query, so it left the scroll where the list was: the item opened in its middle, its
 * name out of sight. The browser's back and forward keep the place they return to.
 */
export function useItemTop() {
  const query = useSearchParams()?.toString();
  const shown = useRef(""),
    returned = useRef("");
  useEffect(() => {
    const note = () => {
      returned.current = pageIdentity(window.location.href);
    };
    window.addEventListener("popstate", note);
    return () => window.removeEventListener("popstate", note);
  }, []);
  useLayoutEffect(() => {
    const from = shown.current,
      to = pageIdentity(window.location.href),
      back = returned.current === to;
    shown.current = to;
    returned.current = "";
    if (!back && opensFromList(from, to))
      window.scrollTo({ top: 0, behavior: "instant" });
  }, [query]);
}
