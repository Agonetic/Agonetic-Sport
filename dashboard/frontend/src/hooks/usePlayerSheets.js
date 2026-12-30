import { useEffect } from "react";
import { cachedResource, useResource } from "../services/resources.js";
import { canRetrySheets } from "../services/player-match-sheets.js";

const revisit = new WeakSet();

/** Keep the available rows on screen. Only a visit after leaving the URL
 * retries a failed group, never a rerender or a remount on the same page. */
export default function usePlayerSheets(key, loader, enabled, options) {
  const resource = useResource(key, loader, enabled, options);
  const { retry } = resource;
  useEffect(() => {
    if (!enabled) return;
    // A server wait may elapse while the visitor is on another page.
    const current = cachedResource(key);
    if (revisit.delete(current) && canRetrySheets(current)) retry();
    const href = window.location.href;
    return () => {
      if (window.location.href === href) return;
      const value = cachedResource(key);
      if (value) revisit.add(value);
    };
  }, [key, enabled, retry]);
  return resource;
}
