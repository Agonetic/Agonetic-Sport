"use client";
import { useResourceBootstrap } from "../services/resource-bootstrap.js";
import { liveFirstKey } from "../services/match-live.js";
import { useHydrated } from "./useStaticRender.js";

/**
 * The state of a match in play that its page's HTML was drawn with (server/live-match.js), while `awaited`: until the
 * feed answers. Null once it is too old; the page's first draw still has it, as its HTML does (components/IfOld.jsx).
 */
export default function useEarlyLive(id, awaited) {
  const bootstrap = useResourceBootstrap(),
    hydrated = useHydrated(),
    key = liveFirstKey(id);
  if (!awaited || (hydrated && Date.now() > bootstrap?.resourceUntil?.[key]))
    return null;
  return bootstrap?.resources?.[key] ?? null;
}
