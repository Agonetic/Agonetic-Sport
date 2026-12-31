// The past conversations beside the assistant: src/services/assistant-conversations.js, and what this tab holds of the
// one on the page (assistant-client.js).
//  G1 a group is a day, a week, then a month, in the reader's own time: Monday begins the week, a year turns well.
//  G2 a clock behind the server's says today, never tomorrow. An empty list has no group.
//  U1 the conversation just used goes first under the question that began it, once, whatever is asked in it later.
//  H1 a tab holds the name with its turns, the finished ones alone; what an older page left there is nothing.
import test from "node:test";
import assert from "node:assert/strict";
import { groupsOf, newsOf, usedNow } from "../dashboard/frontend/src/services/assistant-conversations.js";
import { CONVERSATION_KEY } from "../dashboard/frontend/src/services/account-hint.js";
import { heldConversation, holdConversation } from "../dashboard/frontend/src/services/assistant-client.js";

const at = (...parts) => new Date(...parts).toISOString();
const named = (now, dates, locale = "fr-FR") =>
  groupsOf(dates.map((updatedAt, id) => ({ id, title: "x", updatedAt })), now, locale).map(({ name, items }) => [name, items.length]);

test("G1 a day, a week, a month", () => {
  // Thursday 31 December 2026.
  const now = new Date(2026, 11, 31, 9);
  assert.deepEqual(
    named(now, [at(2026, 11, 31, 0, 1), at(2026, 11, 30, 23, 59), at(2026, 11, 29), at(2026, 11, 28), at(2026, 11, 27, 23), at(2026, 11, 21), at(2026, 11, 20, 23), at(2026, 11, 1), at(2026, 10, 30), at(2025, 11, 25)]),
    [["aujourd’hui", 1], ["hier", 1], ["cette semaine", 2], ["la semaine dernière", 2], ["décembre 2026", 2], ["novembre 2026", 1], ["décembre 2025", 1]],
  );
  // The next day is another year in the same week.
  assert.deepEqual(named(new Date(2027, 0, 1, 9), [at(2026, 11, 31), at(2026, 11, 28)]), [["hier", 1], ["cette semaine", 1]]);
  // On a Monday, the Sunday before is yesterday, the Saturday last week.
  assert.deepEqual(named(new Date(2027, 0, 4, 9), [at(2027, 0, 3), at(2027, 0, 2)]), [["hier", 1], ["la semaine dernière", 1]]);
  assert.deepEqual(named(now, [at(2026, 11, 31), at(2026, 11, 22)], "de-DE"), [["heute", 1], ["letzte Woche", 1]]);
});

test("G2 a clock behind the server's", () => {
  assert.deepEqual(named(new Date(2026, 11, 31, 23, 59), [at(2027, 0, 1, 0, 1)]), [["aujourd’hui", 1]]);
  assert.deepEqual(named(new Date(), []), []);
});

test("U1 the one just used goes first", () => {
  const now = new Date(2026, 11, 31, 9);
  const first = usedNow([], "a", "Qui a marqué ?", now);
  assert.deepEqual(first, [{ id: "a", title: "Qui a marqué ?", updatedAt: now.toISOString() }]);
  const both = usedNow(first, "b", "Et le PSG ?", now);
  assert.deepEqual(both.map((one) => one.id), ["b", "a"]);
  assert.deepEqual(usedNow(both, "a", "Et en 2025 ?", now).map((one) => [one.id, one.title]), [["a", "Qui a marqué ?"], ["b", "Et le PSG ?"]]);
});

test("H1 what the tab holds", (t) => {
  const store = new Map();
  globalThis.sessionStorage = {
    getItem: (key) => store.get(key) ?? null,
    setItem: (key, value) => store.set(key, value),
    removeItem: (key) => store.delete(key),
  };
  t.after(() => delete globalThis.sessionStorage);
  const nothing = { id: null, turns: [] };
  assert.deepEqual(heldConversation(), nothing);
  const done = { question: "q", answer: "a", steps: [], stop: "end" };
  holdConversation("one", [done, { question: "r", answer: "", steps: [], running: true }]);
  assert.deepEqual(heldConversation(), { id: "one", turns: [done] });
  holdConversation(null, []);
  assert.equal(store.size, 0);
  for (const left of [JSON.stringify([done]), "{", "null", '{"id":"x"}', '{"turns":[]}']) {
    store.set(CONVERSATION_KEY, left);
    assert.deepEqual(heldConversation(), nothing, left);
  }
});

test("an alert says whom it found last and when, that nothing is new, or that the plan has no alerts any more", () => {
  const copy = { quiet: "Rien de nouveau", paused: "En pause" };
  const last = { at: "2026-12-28T12:00:00Z", names: ["Khalil Ayari", "Ayyoub Bouaddi"] };
  assert.equal(newsOf({ last }, copy, "fr-FR"), "28 déc. · Khalil Ayari, Ayyoub Bouaddi");
  assert.equal(newsOf({}, copy, "fr-FR"), "Rien de nouveau");
  assert.equal(newsOf({ last, isPaused: true }, copy, "fr-FR"), "En pause");
});
