// What the assistant read before its answer: src/services/assistant-steps.js.
//  S1 a read ends its own step, whatever the order they end in; the end of an unknown one changes nothing.
//  S2 the subject bears its page, and is not said twice; a page that is not the site's is no link.
//  S3 a turn kept without what its reads found still says them. An unknown tool is « thinking ».
//  S4 the line: a single read with its subject, several as their kinds, each once.
import test from "node:test";
import assert from "node:assert/strict";
import { isUnderWay, lineOf, stepsAfter, wordsOf } from "../dashboard/frontend/src/services/assistant-steps.js";

const copy = { thinking: "Réflexion", tools: { fiche_joueur: "Fiche du joueur", meilleurs_joueurs: "Meilleurs joueurs" } };
const nameOf = (key) => ({ goals: "Buts" })[key];

test("S1 each read ends its own step", () => {
  let steps = stepsAfter([], "step", { id: 1, tool: "fiche_joueur", subject: "A" });
  steps = stepsAfter(steps, "step", { id: 2, tool: "fiche_joueur", subject: "B" });
  steps = stepsAfter(steps, "read", { id: 2, ok: true, found: [{ name: "B", page: "/joueurs/?id=p_1" }] });
  assert.deepEqual(steps.map(isUnderWay), [true, false]);
  assert.deepEqual(stepsAfter(steps, "read", { id: 9, ok: true }), steps);
  assert.equal(stepsAfter(steps, "read", { id: 1, ok: false })[0].ok, false);
  assert.equal(isUnderWay({ tool: "fiche_joueur", subject: "A" }), false);
});

test("S2 S3 a step in words", () => {
  const found = [{ name: "Ligue 1", page: "/competitions/?id=l_1" }, { name: "A", page: "/joueurs/?id=p_1" }, { name: "B", page: "https://evil.example" }, { name: "C", page: "//evil.example" }];
  assert.deepEqual(wordsOf({ id: 1, tool: "meilleurs_joueurs", subject: "Ligue 1", measure: "goals", ok: true, found }, copy, nameOf), {
    label: "Meilleurs joueurs",
    subject: "Ligue 1",
    page: "/competitions/?id=l_1",
    measure: "Buts",
    others: [found[1]],
  });
  assert.deepEqual(wordsOf({ tool: "fiche_joueur", subject: "A" }, copy, nameOf), { label: "Fiche du joueur", subject: "A", page: undefined, measure: undefined, others: [] });
  assert.equal(wordsOf({ tool: "demain", subject: null }, copy, nameOf).label, "Réflexion");
});

test("S4 one line for the whole reading", () => {
  const steps = [{ tool: "fiche_joueur", subject: "A" }, { tool: "fiche_joueur", subject: "B" }, { tool: "meilleurs_joueurs", subject: null }];
  assert.deepEqual(lineOf(steps, copy), ["Fiche du joueur", "Meilleurs joueurs"]);
  assert.deepEqual(lineOf(steps.slice(0, 1), copy), ["Fiche du joueur, A"]);
  assert.deepEqual(lineOf(steps.slice(2), copy), ["Meilleurs joueurs"]);
});
