// What a plan lets a person add to their lists of favourites (LISTS in dashboard/shared/plan-access.js). Asked of what the
// person does here, never of what the account brings back: a list over its limit stays whole.
import { LEVELS, LISTS } from "../../../shared/plan-access.js";
import { fantasyProviderFromListId } from "./fantasy-squads.js";

const isOwn = (list) => !fantasyProviderFromListId(list.id);
const players = (list) =>
  list.entries.filter((entry) => entry.kind === "players").length;
const size = (state) =>
  state.lists.reduce((sum, list) => sum + list.entries.length, 0);

/**
 * Why `next` cannot follow `before` at that level, or null: "account" (a visitor), "lists" or "players", with the plan
 * that would take it (`plan`: null at the top). A level not known yet refuses nothing.
 */
export function refusedBy(before, next, level) {
  if (!Number.isInteger(level)) return null;
  const more = next.lists.length > before.lists.length;
  if (level < LEVELS.free)
    return more || size(next) > size(before) ? { reason: "account" } : null;
  const limits = level >= LEVELS.plus ? LISTS.paid : LISTS.free;
  const plan = level >= LEVELS.plus ? null : "plus";
  if (more && next.lists.filter(isOwn).length > limits.lists)
    return { reason: "lists", plan, limits };
  const former = new Map(before.lists.map((list) => [list.id, players(list)]));
  const full = next.lists.some(
    (list) =>
      isOwn(list) &&
      players(list) > limits.players &&
      players(list) > (former.get(list.id) ?? 0),
  );
  return full ? { reason: "players", plan, limits } : null;
}
