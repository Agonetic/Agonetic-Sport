/**
 * Pure rules of the account onboarding popup (VI-178, GitHub #294; docs/COMPTES_SITE.md section 11).
 * Tests: tests/account-onboarding.test.mjs.
 *
 * Kept pure (no React, no DOM) so every trigger, merge, and catalog normalization rule is deterministic
 * and directly testable.
 */
import { normalizeText } from "../model.js";
import { cleanEntry } from "./research-storage.js";

export {
  ONBOARDING_EXCLUDED_PATHS,
  shouldShowOnboarding,
} from "./onboarding-gate.js";
export {
  normalizeSuggestedClubs,
  normalizeSuggestedNations,
  normalizeSuggestedPlayers,
} from "./suggested-items.js";

/** B11: whether a club is already followed, in any list (chosen at sign-up, or before the account). */
export const followsClub = (research) =>
  Array.isArray(research?.lists) &&
  research.lists.some(
    (list) =>
      Array.isArray(list?.entries) &&
      list.entries.some((entry) => entry?.kind === "clubs"),
  );

/**
 * B4: appends valid onboarding selections (clubs, nations, players) to the active list without
 * removing or duplicating any favourite already present. Returns `research` unchanged when there
 * is nothing new to add.
 */
export function mergeOnboardingEntries(research, additions, season = "") {
  if (!research || !Array.isArray(research.lists) || !research.lists.length)
    return research;
  if (!Array.isArray(additions) || !additions.length) return research;
  const activeId = research.lists.some(
    (list) => list.id === research.activeList,
  )
    ? research.activeList
    : research.lists[0].id;
  const target =
    research.lists.find((list) => list.id === activeId) || research.lists[0];
  const seen = new Set(
    (target.entries || []).map((entry) => `${entry.kind}:${entry.id}`),
  );
  const toAdd = [];
  for (const raw of additions) {
    const cleaned = cleanEntry({
      ...raw,
      season: raw?.kind === "players" ? raw.season || season : "",
    });
    if (!cleaned) continue;
    const key = `${cleaned.kind}:${cleaned.id}`;
    if (seen.has(key)) continue;
    seen.add(key);
    toAdd.push(cleaned);
  }
  if (!toAdd.length) return research;
  return {
    ...research,
    lists: research.lists.map((list) =>
      list.id !== target.id
        ? list
        : { ...list, entries: [...(list.entries || []), ...toAdd] },
    ),
  };
}

/**
 * B5, B10: returns the preferences patch for competitions only when the user modified their
 * competitions during onboarding, else null (never alters onboardingComplete when skipped/untouched).
 */
export function competitionPatch({
  touched = false,
  selectedIds = [],
  europeIds = [],
} = {}) {
  if (!touched) return null;
  const ids = [
    ...new Set(
      Array.isArray(selectedIds)
        ? selectedIds.filter((id) => typeof id === "string")
        : [],
    ),
  ];
  const europe = Array.isArray(europeIds) ? europeIds : [];
  const isEurope =
    ids.length > 0 &&
    ids.length === europe.length &&
    europe.every((id) => ids.includes(id));
  return {
    focus: isEurope ? "europe" : "all",
    favoriteLeagueIds: ids,
    onboardingComplete: true,
  };
}

/** Accent-insensitive, case-insensitive local filter over normalized items. */
export function filterOnboardingItems(items, query) {
  const list = Array.isArray(items) ? items : [];
  const needle = normalizeText(query).trim();
  if (!needle) return list;
  return list.filter((item) =>
    normalizeText(`${item?.name || ""} ${item?.subtitle || ""}`).includes(
      needle,
    ),
  );
}
