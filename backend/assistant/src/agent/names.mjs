/**
 * The names an answer can hold and the page each one opens. The tools give a page with most of what they name; a club
 * in a player's row or in a match is a name alone, whose identifier the read behind it held (`hear`). An answer then
 * has its names linked as it is written (`push`), whatever the model linked itself. Only a name the model was given
 * is linked, and only when it means one page. Failure modes: FAILURE_MODES.md, section 3.
 */
import { clubLabel } from "../../../../dashboard/frontend/src/services/club-names.js";
import { nationalFlagCode } from "../../../../dashboard/frontend/src/services/national-flags.js";

export const ID = /^([a-z])_[A-Za-z0-9]{6,8}$/;
/** The page of each kind of identifier, for the rows that give one without its `page`. */
export const PATHS = { p: "/joueurs/", t: "/clubs/", m: "/matchs/", l: "/competitions/" };
/** The names shown for one read. */
export const FOUND_MAX = 4;
/** A longer name is not looked for. */
const NAME_MAX = 72;
/** The characters after a name that can still change what it is. */
const AFTER = 4;
/** What people call a club beside the site's own short name for it. */
const ALSO = { "Paris Saint-Germain": ["PSG"], Marseille: ["OM"], Lyon: ["OL"], Lille: ["LOSC"], "Saint-Étienne": ["ASSE"], Barcelona: ["Barça", "Barca"], "Bayern Munich": ["Bayern"], "Man City": ["Manchester City"], "Man United": ["Manchester United"] };
/** Names that are also words of an answer's language: not read as a name where any word takes a capital. */
const WORDS = new Set(["como", "nice", "reading", "young", "white", "best", "long", "little", "rice", "union", "racing", "sport", "sporting"]);
const SENTENCE = /(?:^|[.!?:…»"“]\s+|^\s*(?:[-*•]|\d+[.)])\s+)[*"“«\s]*$/;
/** The words with a capital that can stand before a name without being part of it. */
const OPENERS = new Set(
  "le la les de du des avec contre pour chez à a et mais si quand en face selon au aux par sur après avant depuis sans entre the at for with against and but in if when on by from after before since between el los las con contra por para y después antes desde entre o os as com no na do da der die das mit gegen für bei und im nach vor seit het met tegen voor bij na il lo i contro per al nel dopo prima depois".split(" "),
);
/** Rows of a result that are there to be told apart, not what was read. */
const ASIDE = new Set(["homonymes", "autres"]);

const isText = (value) => typeof value === "string" && value.length > 0;
const pathOf = (page) => page.replace(/&season=.*$/, "");
const pageOf = (id) => `${PATHS[ID.exec(id)[1]]}?id=${id}`;
const isNation = (name) => Boolean(nationalFlagCode(name));

/** A player's name as people say it, with its particle: « Mbappé », « van Dijk », « De Bruyne »; null for one word or a short one. */
function surnameOf(name) {
  const words = name.split(" ");
  if (words.length < 2) return null;
  const last = words.at(-1);
  const before = words.length > 2 && /^\p{L}{1,3}$/u.test(words.at(-2)) ? `${words.at(-2)} ` : "";
  return last.length < 4 || /^j[uú]nior$/i.test(last) ? null : before + last;
}
const labelsOf = (name) => {
  const label = clubLabel(name);
  return [name, label, ...(ALSO[label] ?? [])];
};
/** The two sides of a match of a result, whichever way it writes them, and its score. */
function sidesOf({ domicile, exterieur, rencontre, score }) {
  if (isText(rencontre)) {
    const [, home, goals, away] = /^(.+?) (?:- |(\d+-\d+)(?: \([^)]*\))? )(.+)$/.exec(rencontre) ?? [];
    return home ? { home, away, score: goals } : null;
  }
  const [home, away] = [domicile, exterieur].map((side) => (isText(side) ? side : side?.nom));
  return isText(home) && isText(away) ? { home, away, score: /^\d+-\d+/.exec(score ?? "")?.[0] } : null;
}

export function createNames() {
  /** Identifier -> name, of what the model was given. */
  const byId = new Map();
  /** A club's registered name -> its page, of every read; null when two clubs have it. */
  const clubs = new Map();
  /** What can be written in an answer -> its page; null when it means two. */
  const pages = new Map();
  /** Every page given with a name. */
  const opened = new Set();
  let pattern = null,
    longest = 0, // Of the names looked for: the text is held back by as much, so that none goes on by half.
    held = "",
    line = "",
    said = new Set();

  const put = (map, name, page) => map.set(name, map.has(name) && (map.get(name) === null || pathOf(map.get(name)) !== pathOf(page)) ? null : page);
  function add(names, page) {
    pattern = null;
    for (const name of new Set(names)) if (name && name.length >= 2 && name.length <= NAME_MAX && !/[[\]()|\n]/.test(name)) put(pages, name, page);
  }
  /** The names of a result put to their pages; `found`: those to show, in its order. */
  function gather(value, found, isAside = false) {
    if (isText(value)) {
      for (const name of value.split(" · ")) if (clubs.get(name)) add(labelsOf(name), clubs.get(name));
      return;
    }
    if (value === null || typeof value !== "object") return;
    const show = (name, page) => !isAside && !found.some((one) => one.page === page) && found.push({ name, page });
    const page = isText(value.page) && value.page.startsWith("/") ? value.page : null;
    const id = [value.match, value.id].find((one) => isText(one) && ID.test(one));
    const kind = id && ID.exec(id)[1];
    const sides = kind === "m" ? sidesOf(value) : null;
    const name = value.nom ?? value.joueur ?? value.club;
    if (sides) {
      const [home, away] = [sides.home, sides.away].map(clubLabel);
      byId.set(id, `${home} – ${away}`);
      const between = [" – ", " - ", "-", ...(sides.score ? [` ${sides.score} `, ` ${sides.score.replace("-", "–")} `, ` ${sides.score.replace("-", " – ")} `] : [])];
      add([[home, away], [sides.home, sides.away]].flatMap((pair) => between.map((sign) => pair.join(sign))), page ?? pageOf(id));
      show(`${home} – ${away}`, page ?? pageOf(id));
      for (const side of [sides.home, sides.away]) gather(side, found, true);
    } else if (kind && kind !== "m" && isText(name)) {
      // A national team's identifier looks like a club's: without its page, it has none.
      const own = page ?? (kind === "t" && isNation(name) ? null : PATHS[kind] && pageOf(id));
      byId.set(id, kind === "t" ? clubLabel(name) : name);
      if (own) {
        // A country is more often a place than its team: the model links it itself.
        if (!own.startsWith("/nations/")) add(kind === "t" ? labelsOf(name) : kind === "p" ? [name, surnameOf(name)] : [name], own);
        opened.add(own);
        show(byId.get(id), own);
      }
    } else if (page?.startsWith("/competitions/")) {
      const only = value.competition ?? (value.competitions?.length === 1 ? value.competitions[0] : null);
      if (isText(only)) add([only], page);
    }
    for (const [key, inner] of Object.entries(value)) gather(inner, found, isAside || ASIDE.has(key));
  }

  /** Whether the name at `start` stands for itself there, `before` being its line up to it. */
  function isWhole(name, before, after) {
    if (/[\p{L}\p{N}]$/u.test(before) || /^[\p{L}\p{N}]/u.test(after)) return false;
    if (/^(?: \p{Lu}|-\p{L}| 0\d)/u.test(after)) return false;
    const [, previous] = /(?:^|[^\p{L}])(\p{Lu}(?:\.|[\p{L}\p{M}]*))[ -]$/u.exec(before) ?? [];
    if (previous && !OPENERS.has(previous.toLowerCase()) && !/^\p{Lu}{2,3}$/u.test(previous)) return false;
    return !(WORDS.has(name.toLowerCase()) && SENTENCE.test(before));
  }
  /** What can go on of the text held, its names linked; `isOver`: nothing that could change it is coming. */
  function release(isOver) {
    if (!pattern) {
      const known = [...pages].filter(([, page]) => page).map(([name]) => name).sort((a, b) => b.length - a.length);
      longest = known.length && known[0].length + AFTER;
      pattern = new RegExp(known.map((name) => name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|") || "(?!)", "gu");
    }
    const until = isOver ? held.length : held.length - longest;
    if (until <= 0) return "";
    let out = "",
      at = 0;
    const go = (text, shown = text) => {
      out += shown;
      line = (line + text).slice((line + text).lastIndexOf("\n") + 1);
    };
    for (const { 0: name, index } of held.matchAll(pattern)) {
      if (index >= until) break;
      go(held.slice(at, index));
      const page = pages.get(name);
      const isRow = /^\s*\|/.test(line);
      const isLinked = isWhole(name, line, held.slice(index + name.length)) && (isRow || !said.has(pathOf(page)));
      if (isLinked) said.add(pathOf(page));
      go(name, isLinked ? `[${name}](${page})` : name);
      at = index + name.length;
    }
    if (at < until) {
      go(held.slice(at, until));
      at = until;
    }
    held = held.slice(at);
    return out;
  }

  function hear(body) {
    if (body === null || typeof body !== "object") return;
    const id = body.teamId ?? body.team_id ?? body.id;
    const name = isText(body.team) ? body.team : isText(body.team_name) ? body.team_name : body.name;
    if (isText(id) && id.startsWith("t_") && ID.test(id) && isText(name) && !isNation(name)) put(clubs, name, pageOf(id));
    for (const inner of Object.values(body)) hear(inner);
  }

  return {
    /** The name of an identifier the model was given. */
    get: (id) => byId.get(id),
    /** Whether a page came with a name. */
    opens: (page) => opened.has(page),
    /** A read's own answer, before the tool shortens it: whose identifier each club has. */
    hear,
    /** A tool's result: its names can be linked from now on. Gives the first ones, { name, page }, for the reader to see what was read. */
    learn(value) {
      const found = [];
      gather(value, found);
      return found.slice(0, FOUND_MAX);
    },
    push(text) {
      held += text;
      return release(false);
    },
    /** All that is held: a link of the model's follows, or nothing does. */
    flush: () => release(true),
    /** A link the model wrote, as it goes on. */
    pass(words, address) {
      said.add(pathOf(address));
      line += words;
    },
    /** The turn's text was taken back. */
    drop() {
      held = "";
      line = "";
      said = new Set();
    },
  };
}
