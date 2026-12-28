"use client";
import { useCallback, useMemo, useState } from "react";
import { useHydrated } from "./useStaticRender.js";

const FIELD = "__vegaKept";

function read(name) {
  try {
    return window.history.state?.[FIELD]?.[name];
  } catch {
    return undefined;
  }
}

/** What an address changed in place (a filter) hands to replaceState, instead of null: the places kept so far. */
export function keptState() {
  const kept = window.history.state?.[FIELD];
  return kept ? { [FIELD]: kept } : null;
}

/** Written past the router's own replaceState, with everything the entry holds: its tree, the phone's tab. */
function write(name, value) {
  try {
    const state = window.history.state;
    History.prototype.replaceState.call(
      window.history,
      { ...state, [FIELD]: { ...state?.[FIELD], [name]: value } },
      "",
      window.location.href,
    );
  } catch {
    // Refused (too many in a row, a private window): kept as long as the page is on screen, as any state.
  }
}

/**
 * useState for a list's place (its page, its order), kept with the address in the tab's history: an item opened from
 * page 3, then « back », shows page 3 again. A new visit of the same address starts from `initial`.
 *
 * `name` says what is kept and for which list (its season); without one, nothing is. The setter's second argument is what
 * the history keeps when it is not the whole value.
 */
export function useEntryState(name, initial) {
  // The page's HTML was made without the history: read once it has hydrated, at once for a page drawn later.
  const hydrated = useHydrated();
  const kept = useMemo(
    () => (hydrated && name ? read(name) : undefined),
    [hydrated, name],
  );
  const [changed, setChanged] = useState(null);
  const set = useCallback(
    (value, keep = value) => {
      if (name) write(name, keep);
      setChanged({ name, value });
    },
    [name],
  );
  const value = changed && changed.name === name ? changed.value : kept;
  return [value === undefined ? initial : value, set];
}
