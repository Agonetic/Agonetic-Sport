// What each plan lets a person add to their lists (docs/COMPTES_SITE.md section 16, F4).
import assert from "node:assert/strict";
import test from "node:test";
import { LISTS } from "../dashboard/shared/plan-access.js";
import { refusedBy } from "../dashboard/frontend/src/services/list-limits.js";

const player = (n) => ({ kind: "players", id: `p_${n}` });
const list = (id, count, more = []) => ({ id, entries: [...Array.from({ length: count }, (_, n) => player(n)), ...more] });
const state = (...lists) => ({ lists });
const lists = (count) => state(...Array.from({ length: count }, (_, n) => list(`l${n}`, 0)));

test("F4 a visitor keeps no favourite: what is there stays, and can be taken off", () => {
  const held = state(list("main", 4));
  assert.deepEqual(refusedBy(held, state(list("main", 5)), 0), { reason: "account" });
  assert.deepEqual(refusedBy(held, state(list("main", 4, [{ kind: "clubs", id: "t_a" }])), 0), { reason: "account" });
  assert.equal(refusedBy(held, state(list("main", 3)), 0), null);
  assert.equal(refusedBy(held, held, 0), null);
});

test("F4 a free account: three lists, ten players each; clubs and nations do not count", () => {
  const { lists: most, players } = LISTS.free;
  assert.equal(refusedBy(lists(most - 1), lists(most), 1), null);
  assert.deepEqual(refusedBy(lists(most), lists(most + 1), 1), { reason: "lists", plan: "plus", limits: LISTS.free });
  assert.equal(refusedBy(state(list("main", players - 1)), state(list("main", players)), 1), null);
  assert.equal(refusedBy(state(list("main", players)), state(list("main", players + 1)), 1).reason, "players");
  assert.equal(refusedBy(state(list("main", players)), state(list("main", players, [{ kind: "clubs", id: "t_a" }])), 1), null);
});

test("F4 a list already over its limit stays whole, loses players, and lets the others grow", () => {
  const over = list("main", 40);
  assert.equal(refusedBy(state(over, list("b", 2)), state(over, list("b", 3)), 1), null);
  assert.equal(refusedBy(state(over), state(list("main", 39)), 1), null);
  assert.equal(refusedBy(state(over), state(list("main", 41)), 2).plan, null);
  assert.equal(refusedBy(lists(8), lists(7), 1), null);
});

test("F4 Plus and above: a hundred lists of thirty; a squad brought from a fantasy game is not one of them", () => {
  for (const level of [2, 3, 4]) {
    assert.equal(refusedBy(state(list("main", 29)), state(list("main", 30)), level), null);
    assert.deepEqual(refusedBy(state(list("main", 30)), state(list("main", 31)), level), { reason: "players", plan: null, limits: LISTS.paid });
  }
  const squad = list("fantasy-fpl", 15);
  assert.equal(refusedBy(state(list("fantasy-fpl", 14)), state(squad), 1), null);
});

test("F4 while the level is not known, or the accounts do not answer, nothing is refused", () => {
  for (const level of [null, "error"]) assert.equal(refusedBy(lists(3), lists(9), level), null);
});
