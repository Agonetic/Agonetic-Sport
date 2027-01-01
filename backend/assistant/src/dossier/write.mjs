/**
 * The words of a dossier: one call to the model, on instructions that never change and on figures alone. Nothing the
 * reader typed goes in, so that a page others will open says only what the figures say, and so that it serves whoever
 * asks for the same match. What comes back is read before anyone sees it (`faultsOf`): a figure that is not among
 * those given, or is another club's, has that text alone written again, once; still there, its part is left out and
 * the page keeps its drawing. Failure modes: FAILURE_MODES.md, section 10.
 */
import Anthropic from "@anthropic-ai/sdk";

/** A language's name in French, as the instructions are: « anglais ». */
const languageOf = (lang) => new Intl.DisplayNames(["fr"], { type: "language" }).of(lang);
/** A change of the instructions: the dossiers already kept are written again instead of read. */
export const WORDS_VERSION = 2;
/** Twice what the longest dossier takes, its thinking included. */
const MAX_TOKENS = 5000;
/** The parts beside the title and the lead, by the name the model gives them, and what each needs to be written. */
const PARTS = { prevision: ["forecast", (told) => told.prevision_agonetic], forme: ["form", () => true], tirs: ["shots", (told) => told.domicile.tirs && told.exterieur.tirs], joueurs: ["players", (told) => told.domicile.joueurs_cles && told.exterieur.joueurs_cles] };
/** Characters: what the page has room for, with some slack over what is asked. */
const MOST = { title: 90, lead: 420, partTitle: 80, text: 420 };

export const RULES = `Tu es Agon, l'analyste d'Agonetic Sport, un site d'analyse du football. Tu écris les textes d'un dossier d'avant-match : une page que des lecteurs s'envoient. La page dessine déjà les chiffres (chances, derniers matchs, tirs sur le terrain, fiches des joueurs). Tes textes disent ce qu'il faut y voir.

# Ce que tu écris
- titre : l'histoire du match en une phrase courte, 70 caractères au plus. Le constat le plus frappant des données, pas un slogan ni « Équipe A – Équipe B ».
- chapeau : deux phrases, 300 caractères au plus. Pourquoi ce match est intéressant, avec les deux équipes.
- Chaque partie a un titre de 55 caractères au plus, qui est un constat, et un texte d'une ou deux phrases, 280 caractères au plus :
  - prevision : ce que disent les chances des deux équipes, et ce qui les explique dans les données.
  - forme : leurs derniers matchs, et l'écart entre leur classement et celui que leurs occasions leur donneraient, s'il est net.
  - tirs : comment chacune tire (nombre, qualité, endroit) et ce que l'autre concède, sur les derniers matchs de la forme, toutes compétitions confondues.
  - joueurs : qui surveiller de chaque côté, et pourquoi.
- Ne répète pas le même constat d'une partie à l'autre : chacune apporte le sien.

# Les chiffres
- Chaque chiffre vient des données, recopié tel quel, en chiffres et non en lettres, sauf 1 devant un nom : « un but », pas « 1 but ». Ne calcule rien : ni écart, ni somme, ni moyenne, ni « deux fois plus ». Deux ou trois chiffres par texte suffisent.
- Un chiffre se dit avec son échantillon quand il est court : « sur ses 5 derniers matchs ».
- Une phrase nomme l'équipe à qui est chacun de ses chiffres : jamais « le premier reçoit le dernier, à 1 point ». Une phrase qui ne nomme qu'une équipe ne porte que les chiffres de celle-ci.
- Une confrontation passée se dit avec sa compétition quand ce n'est pas celle du match à venir. Les données ne disent pas dans quel stade elle s'est jouée : ne le dis pas.
- N'écris rien que les données ne disent pas. Ta mémoire du football est périmée : pas d'entraîneur, de blessé, de transfert, d'enjeu ni d'ambiance. Ne dis pas qui est absent, ni qui jouera à coup sûr.
- « xg » : la qualité des occasions, en buts attendus. Écris « xG », et dis « buts attendus » la première fois. « place_selon_les_occasions » : la place que l'équipe aurait si ses résultats suivaient ses occasions. « note Agonetic » : la note du site, sur 100, où 50 est un match ordinaire.
- Les chances sont les estimations du modèle d'Agonetic, sans certitude. Pas de conseil de pari, ni de favori à jouer, ni de cote.

# Le ton
- Clair, direct, précis, comme un bon journaliste qui aime les données. Des mots simples, pas de jargon, pas de superlatif vide, pas de question, pas de point d'exclamation.
- Texte seul : ni Markdown, ni lien, ni émoji, ni tiret long. Les clubs et les joueurs sous le nom des données.
- Tout est écrit dans la langue demandée, avec ses usages pour les nombres.`;

const PART = { type: "object", additionalProperties: false, required: ["titre", "texte"], properties: { titre: { type: "string" }, texte: { type: "string" } } };
/** The schema of the texts `names`: "titre", "chapeau" or a part. */
function schemaOf(names) {
  const properties = Object.fromEntries(names.map((name) => [name, name in PARTS ? PART : { type: "string" }]));
  return { type: "object", additionalProperties: false, required: Object.keys(properties), properties };
}

const FIGURE = /\d+(?:[.,]\d+)?/g;
const numberOf = (text) => Number(text.replace(",", "."));
/** Every figure of a value, its keys left out: numbers, and those of its texts (a date, a score). */
function figuresIn(value, into = new Set()) {
  if (typeof value === "number") for (const digits of [0, 1, 2]) into.add(Math.round(value * 10 ** digits) / 10 ** digits);
  else if (typeof value === "string") for (const [found] of value.matchAll(FIGURE)) into.add(numberOf(found));
  else if (value !== null && typeof value === "object") for (const inner of Object.values(value)) figuresIn(inner, into);
  return into;
}
const sentencesOf = (text) => text.split(/(?<=[.;!?…])\s+/);

/**
 * What is wrong with a text, in words the model can act on; empty when nothing is. A sentence that names one of the two
 * clubs alone may only hold that club's figures and those of the match itself.
 */
export function faultsOf(text, told, most) {
  const faults = [];
  if (!text.trim()) return ["il est vide"];
  if (text.length > most) faults.push(`il a ${text.length} caractères, ${most} au plus`);
  if (/https?:|www\.|[<>[\]*_#`|]|\p{Extended_Pictographic}/u.test(text)) faults.push("il contient un lien, du Markdown ou un symbole");
  const { domicile, exterieur, ...common } = told;
  const shared = figuresIn(common, new Set([100]));
  const clubs = [domicile, exterieur].map((side) => ({ name: side.nom, figures: figuresIn(side) }));
  for (const sentence of sentencesOf(text)) {
    const named = clubs.filter(({ name }) => sentence.includes(name));
    // A club's name can hold a figure of its own (« Schalke 04 »).
    const bare = clubs.reduce((left, { name }) => left.replaceAll(name, ""), sentence);
    for (const [found] of bare.matchAll(FIGURE)) {
      const figure = numberOf(found);
      if (shared.has(figure) || (named.length === 1 ? named : clubs).some(({ figures }) => figures.has(figure))) continue;
      faults.push(clubs.some(({ figures }) => figures.has(figure)) ? `${found} n'est pas un chiffre de ${named[0].name}` : `${found} n'est pas dans les données`);
    }
  }
  return faults;
}

/** A text as the base can hold it (backend/account/src/dossier-store.mjs): no NUL, no half of a character. */
const tidy = (text) => text.replaceAll("\0", "").toWellFormed().trim();

/** The model's answer in the page's shape, and what is wrong with each of its texts: [name, faults]. */
function readingOf(said, parts, told) {
  const texts = [["titre", said.titre, MOST.title], ["chapeau", said.chapeau, MOST.lead], ...parts.flatMap((name) => [[`${name}.titre`, said[name]?.titre, MOST.partTitle], [`${name}.texte`, said[name]?.texte, MOST.text]])];
  const faults = new Map(texts.map(([name, text, most]) => [name, typeof text === "string" ? faultsOf(text, told, most) : ["il manque"]]).filter(([, found]) => found.length));
  const words = { title: faults.has("titre") ? null : tidy(said.titre), lead: faults.has("chapeau") ? null : tidy(said.chapeau) };
  for (const name of parts) if (!faults.has(`${name}.titre`) && !faults.has(`${name}.texte`)) words[PARTS[name][0]] = { title: tidy(said[name].titre), text: tidy(said[name].texte) };
  return { words, faults };
}

/** The dossier could not be written: the model refused, was cut, or gave nothing that holds. */
export class NotWritten extends Error {}

/**
 * The words for `told` (facts.mjs) in the language `lang`: { title, lead, forecast?, form?, shots?, players? }, a part
 * left out when it did not pass. `spend`: told of each call's usage as soon as it ends. Two calls at most.
 */
export async function wordsOf(told, { client, model, effort, lang, spend = () => {}, signal = null }) {
  const parts = Object.keys(PARTS).filter((name) => PARTS[name][1](told));
  const messages = [{ role: "user", content: `Langue : ${languageOf(lang)}.\nDonnées du match :\n${JSON.stringify(told)}` }];
  let texts = null,
    asked = ["titre", "chapeau", ...parts],
    reading = null;
  for (let turn = 0; turn < 2; turn += 1) {
    const stream = client.beta.messages.stream(
      { model, max_tokens: MAX_TOKENS, system: RULES, output_config: { effort, format: { type: "json_schema", schema: schemaOf(asked) } }, messages },
      { signal },
    );
    let message;
    try {
      message = await stream.finalMessage();
    } catch (error) {
      // The API is busy, or refuses: no dossier for now. A question stopped, or a fault of ours, is not that.
      if (signal?.aborted || !(error instanceof Anthropic.APIError)) throw error;
      throw new NotWritten(error.type ?? error.name);
    } finally {
      const usage = message?.usage ?? stream.currentMessage?.usage;
      if (usage) spend(usage);
    }
    // Refused, cut short, or a schema never met: nothing of it is used, and the same is asked once more.
    if (message.stop_reason !== "end_turn") {
      if (message.stop_reason === "refusal") break;
      continue;
    }
    const said = parsed(message.content.findLast((block) => block.type === "text")?.text);
    if (!said) continue;
    texts = { ...texts, ...said };
    reading = readingOf(texts, parts, told);
    if (!reading.faults.size) break;
    // Only what was refused is written again: the rest is good, and a whole dossier twice is half its price.
    asked = [...new Set([...reading.faults.keys()].map((name) => name.split(".")[0]))];
    const list = [...reading.faults].map(([name, faults]) => `- ${name} : ${faults.join(" ; ")}`).join("\n");
    messages.push({ role: "assistant", content: message.content }, { role: "user", content: `Des textes ne passent pas la relecture :\n${list}\nRéécris seulement : ${asked.join(", ")}. Le reste est gardé tel quel.` });
  }
  // Without its title a dossier has no story to tell; a missing part only leaves its drawing alone.
  if (!reading?.words.title) throw new NotWritten(reading ? "title" : "model");
  return reading.words;
}

function parsed(text) {
  try {
    const value = JSON.parse(text);
    return value !== null && typeof value === "object" ? value : null;
  } catch {
    return null;
  }
}
