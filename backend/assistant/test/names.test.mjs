// The names of an answer and the page each one opens (src/agent/names.mjs), and the questions it ends with (src/agent/next.mjs).
// FAILURE_MODES.md, section 3: L18 to L22.
import test from "node:test";
import assert from "node:assert/strict";
import { createLinks } from "../src/agent/links.mjs";
import { createNames, FOUND_MAX } from "../src/agent/names.mjs";
import { createNext } from "../src/agent/next.mjs";

const PSG = "/clubs/?id=t_41iFW3", LENS = "/clubs/?id=t_38NVJO", MBAPPE = "/joueurs/?id=p_217YMB";
/** What the read API said, in its own words, and what the tool made of it. */
const RAW = { data: { rows: [{ teamId: "t_41iFW3", team: "Paris Saint-Germain FC" }, { id: "t_38NVJO", name: "Racing Club de Lens" }, { id: "t_1gkhxH", name: "Arsenal FC" }, { id: "t_2ysHaw", name: "France" }] } };
const VALUE = {
  joueurs: [{ id: "p_217YMB", nom: "Kylian Mbappé", club: "Paris Saint-Germain FC", page: MBAPPE }, { id: "p_3WzTQX", nom: "E. Haaland" }],
  derniers_matchs: [{ match: "m_1zb4HL", domicile: "Racing Club de Lens", exterieur: "Paris Saint-Germain FC", score: "0-2", page: "/matchs/?id=m_1zb4HL" }],
  pays: "France",
};
function known(value = VALUE, raw = RAW) {
  const names = createNames();
  names.hear(raw);
  names.learn(value);
  return names;
}
/** An answer through the links, cut in pieces of `size`. */
function written(text, names = known(), size = 1000) {
  const links = createLinks([], names);
  links.learn(VALUE);
  return (text.match(new RegExp(`[^]{1,${size}}`, "gu")) ?? []).map((piece) => links.push(piece)).join("") + links.end();
}

test("a name the tools gave opens its page, the first time it is written (L18)", () => {
  assert.equal(written("Kylian Mbappé mène. Kylian Mbappé joue au Paris Saint-Germain."), `[Kylian Mbappé](${MBAPPE}) mène. Kylian Mbappé joue au [Paris Saint-Germain](${PSG}).`);
  assert.equal(written("Avec **Lens**, Mbappé et Haaland's goals."), `Avec **[Lens](${LENS})**, [Mbappé](${MBAPPE}) et [Haaland](/joueurs/?id=p_3WzTQX)'s goals.`);
  assert.equal(written("Il est à Arsenal. Lens attend."), `Il est à Arsenal. [Lens](${LENS}) attend.`);
  assert.equal(written("Le PSG a gagné."), `Le [PSG](${PSG}) a gagné.`);
});

test("however the text arrives, the same links (L18)", () => {
  const said = `Après Lens – Paris Saint-Germain, [Mbappé](${MBAPPE}) reste devant Haaland.\n\n| Joueur | Club |\n|---|---|\n| Kylian Mbappé | Paris Saint-Germain |\n| Haaland | Arsenal |`;
  const whole = written(said);
  assert.match(whole, /\[Lens – Paris Saint-Germain\]\(\/matchs\/\?id=m_1zb4HL\)/);
  for (const size of [1, 3, 17, 64]) assert.equal(written(said, known(), size), whole, String(size));
});

test("the model's own link counts as the first; a table links each of its lines (L18)", () => {
  assert.equal(written(`[Mbappé](${MBAPPE}) puis Kylian Mbappé.`), `[Mbappé](${MBAPPE}) puis Kylian Mbappé.`);
  assert.equal(written("| Mbappé | Lens |\n| Mbappé | PSG |"), `| [Mbappé](${MBAPPE}) | [Lens](${LENS}) |\n| [Mbappé](${MBAPPE}) | [PSG](${PSG}) |`);
});

test("a match is found under its score too (L18)", () => {
  assert.equal(written("Lens 0-2 Paris Saint-Germain, le 3 janvier."), "[Lens 0-2 Paris Saint-Germain](/matchs/?id=m_1zb4HL), le 3 janvier.");
});

test("a part of another name, a country, a name nobody read: left as words (L19)", () => {
  for (const text of ["Ethan Mbappé joue.", "Mbappé-Lottin joue.", "Lensois et Mbappés.", "Il joue en France.", "Arsenal est loin.", "Lens Est."]) assert.equal(written(text), text);
});

test("a name two people or two clubs share opens nothing (L19)", () => {
  const names = known({ joueurs: [{ id: "p_1BdwT6", nom: "Luis Suárez" }, { id: "p_2aaaaa", nom: "Denis Suárez" }, { id: "p_3aaaaa", nom: "Pedro" }, { id: "p_4aaaaa", nom: "Pedro" }] });
  assert.equal(written("Suárez, Pedro et Luis Suárez.", names), "Suárez, Pedro et [Luis Suárez](/joueurs/?id=p_1BdwT6).");
});

test("a word of the language that is also a club's name is not taken for it as a sentence begins (L19)", () => {
  const names = known({ clubs: [{ id: "t_0oXTvZ", club: "Calcio Como 1907" }] });
  assert.equal(written("Como líder, manda. Ganó al Como.", names), "Como líder, manda. Ganó al [Como](/clubs/?id=t_0oXTvZ).");
});

test("what a read found: a few names and their pages, the namesakes aside (L20)", () => {
  const names = createNames();
  names.hear(RAW);
  assert.deepEqual(names.learn(VALUE), [{ name: "Kylian Mbappé", page: MBAPPE }, { name: "E. Haaland", page: "/joueurs/?id=p_3WzTQX" }, { name: "Lens – Paris Saint-Germain", page: "/matchs/?id=m_1zb4HL" }]);
  const clubs = Array.from({ length: 9 }, (_, i) => ({ id: `t_aaaaa${i}`, club: `Club ${i}` }));
  assert.equal(names.learn({ clubs }).length, FOUND_MAX);
  assert.deepEqual(names.learn({ id: "t_2s2eyG", nom: "Olympique de Marseille", homonymes: [{ id: "t_v0017704", nom: "US Marseille Endoume" }] }), [{ name: "Marseille", page: "/clubs/?id=t_2s2eyG" }]);
  assert.deepEqual(names.learn({ erreur: "Aucun joueur de ce nom." }), []);
  assert.deepEqual(names.learn({ id: "t_2ysHaw", nom: "France", page: "/nations/?id=t_2ysHaw" }), [{ name: "France", page: "/nations/?id=t_2ysHaw" }]);
});

test("the questions an answer ends with are taken out of it, however it is cut (L21)", () => {
  const said = "Mbappé, avec 8 buts.\n\n<suites>\n- Et en Liga ?\n2. **Qui le suit** ?\nEt en Liga ?\n[Haaland](/joueurs/?id=p_3WzTQX) fait mieux ?\nUne quatrième ?\n</suites>";
  for (const size of [1, 4, 1000]) {
    const next = createNext();
    const shown = said.match(new RegExp(`[^]{1,${size}}`, "gu")).map((piece) => next.push(piece)).join("") + next.end();
    assert.equal(shown.trimEnd(), "Mbappé, avec 8 buts.", String(size));
    assert.deepEqual(next.questions, ["Et en Liga ?", "Qui le suit ?", "Haaland fait mieux ?"]);
  }
});

test("no block, a block cut short, a sign that begins none: nothing lost, nothing half said (L21)", () => {
  const all = (text) => {
    const next = createNext();
    return [next.push(text) + next.end(), next.questions];
  };
  assert.deepEqual(all("Moins de 2 buts (< 2) <s"), ["Moins de 2 buts (< 2) <s", []]);
  assert.deepEqual(all("Oui.\n<suites>\nEt demain ?\nEt après-dem"), ["Oui.", ["Et demain ?"]]);
  assert.deepEqual(all(`Oui.<suites>\n${"x".repeat(200)}\n\n</suites> Fin.`), ["Oui. Fin.", []]);
  const next = createNext();
  next.push("Je regarde. <suites>\nEt ?");
  next.drop();
  assert.deepEqual([next.push("Oui.") + next.end(), next.questions], ["Oui.", []]);
});
