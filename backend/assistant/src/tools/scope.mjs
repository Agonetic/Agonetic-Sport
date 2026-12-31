/**
 * What a question names, turned into what the read API takes: a season, a competition, a national team.
 * People and models write « Ligue 1 », « 2026 » or « Espagne »; the reads take ids and Agonetic's season labels.
 */
import { clubSeason } from "../../../../dashboard/frontend/src/services/club-season.js";
import { nationalFlagCode, sameNationalTeam } from "../../../../dashboard/frontend/src/services/national-flags.js";
import { regionCodes, regionName } from "../../../../dashboard/frontend/src/i18n/region-names.js";

/** A question the tool cannot answer as asked, said to the model with what would work. */
export class ToolRefusal extends Error {
  constructor(message, details = {}) {
    super(message);
    this.details = details;
  }
}

const MANIFEST_TTL_MS = 5 * 60 * 1000;
const MANIFEST_STALE_MS = 60 * 60 * 1000;
export const fold = (text) =>
  String(text ?? "")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, " ")
    .trim();

// The names people give the competitions whose name in the base is another, or is shared by several countries.
const ALIASES = Object.entries({
  "Champions League": ["ligue des champions", "ldc", "c1", "ucl", "uefa champions league"],
  "Europa League": ["ligue europa", "c3", "uel", "uefa europa league"],
  "Conference League": ["ligue conference", "c4", "uecl", "europa conference league", "uefa conference league"],
  "World Cup": ["coupe du monde", "mondial", "fifa world cup"],
  LaLiga: ["liga", "la liga", "championnat d espagne", "liga espagnole"],
  "Liga Portugal": ["liga portugaise", "championnat du portugal", "primeira liga"],
}).flatMap(([name, words]) => words.map((word) => [word, { name }]));
const BY_COUNTRY = Object.entries({
  "premier league": ["Premier League", "ENG"],
  epl: ["Premier League", "ENG"],
  "serie a": ["Serie A", "ITA"],
  "serie b": ["Serie B", "ITA"],
  bundesliga: ["Bundesliga", "GER"],
  "super lig": ["Super Lig", "INT"],
}).map(([word, [name, country]]) => [word, { name, country }]);
const KNOWN = new Map([...ALIASES, ...BY_COUNTRY]);

/**
 * The catalogue of seasons and competitions, read once in a while: public, the same for everyone. Past its time it still
 * answers while the next one is read, so that no reader waits for it; past MANIFEST_STALE_MS it does not.
 */
export function createCatalogue({ now = Date.now } = {}) {
  let held = null,
    isRefreshing = false;
  // Each reader waits on their own read: one who leaves cancels it, and must not cancel another's.
  const load = async (read) => {
    const { defaultSeason, seasons, competitions, clubsAhead } = await read("/api/dashboard/manifest");
    held = { value: { defaultSeason, seasons, competitions, clubsAhead }, readAt: now() };
    return held.value;
  };
  return async function catalogue(read) {
    const age = held ? now() - held.readAt : Infinity;
    if (age >= MANIFEST_STALE_MS) return load(read);
    const { value } = held;
    if (age >= MANIFEST_TTL_MS && !isRefreshing) {
      isRefreshing = true;
      // One that fails is tried again by the next question.
      load(read).catch(() => {}).finally(() => (isRefreshing = false));
    }
    return value;
  };
}

const COMPETITION_ID = /^l_(?:[A-Za-z0-9]{6}|v\d{7})$/;
const describe = (c) => ({ id: c.id, nom: c.name, pays: c.country });

/** The competition named or identified by `text`; several or none are said with the closest names. */
export function competitionOf({ competitions }, text) {
  if (COMPETITION_ID.test(text)) {
    const found = competitions.find((c) => c.id === text);
    if (found) return found;
    throw new ToolRefusal("Aucune compétition avec cet identifiant.");
  }
  const wanted = fold(text);
  const known = KNOWN.get(wanted);
  if (known) {
    const found = competitions.find((c) => c.name === known.name && (!known.country || c.country === known.country));
    if (found) return found;
  }
  const exact = competitions.filter((c) => fold(c.name) === wanted || fold(`${c.name} ${c.country}`) === wanted);
  if (exact.length === 1) return exact[0];
  const near = exact.length ? exact : competitions.filter((c) => wanted && (fold(c.name).includes(wanted) || wanted.includes(fold(c.name))));
  if (near.length === 1) return near[0];
  throw new ToolRefusal(near.length ? "Plusieurs compétitions portent ce nom : reprendre avec l'identifiant de la bonne." : "Compétition inconnue d'Agonetic.", {
    competitions: (near.length ? near : competitions).slice(0, 60).map(describe),
  });
}

const SEASON = /^(\d{4})(?:[/-](\d{4}|\d{2}))?$/;

const yearOfEdition = (name) => /(?:^|\D)(\d{4})(?!\d)/.exec(name)?.[1];

/** The reads use a slash-separated pair. Some tournaments are filed under the season that ends in their year. */
export function seasonOf({ defaultSeason, seasons }, text, competition = null) {
  const value = text ?? defaultSeason;
  const asked = SEASON.exec(value);
  const exact = !asked && competition?.seasons.includes(value) ? value : null;
  const start = asked?.[1] ?? (exact && yearOfEdition(exact));
  if (!start) throw new ToolRefusal("Saison attendue sous la forme 2026/2027.");
  const year = Number(start);
  const end = asked?.[2];
  if (end && end !== String(year + 1).slice(-end.length))
    throw new ToolRefusal("La deuxième année doit suivre la première.");
  let label = `${year}/${year + 1}`;
  if (competition && !end) {
    const startsIn = (season) => seasons.find((s) => s.id === season)?.chunks
      ?.some((c) => c.leagueId === competition.id && c.meta?.startDate?.startsWith(start));
    const previous = `${year - 1}/${year}`;
    if (!startsIn(label) && startsIn(previous)) label = previous;
  }
  return { label, year: start, exact };
}

/** Keep an explicit season, including the site's default for a club already in its next season. */
export const clubSeasonOf = (known, club, text, competition) =>
  seasonOf(known, text ?? (club ? clubSeason(known, club, known.defaultSeason) : undefined), competition);

/** Match aliases without rewriting the native key expected by the standings API. */
export function editionOf(competition, { label, year, exact }) {
  if (exact) return exact;
  const pair = competition.seasons.find((s) => s.replace("-", "/") === label);
  if (pair) return pair;
  if (competition.seasons.includes(year)) return year;
  const named = new Set(competition.seasons.filter((s) => !SEASON.test(s) && yearOfEdition(s) === year));
  if (named.size === 1) return [...named][0];
  throw new ToolRefusal(`Préciser une édition de ${competition.name} pour ${label}.`, { competition: competition.name, saisons: competition.seasons });
}

const TEAM_ID = /^t_(?:[A-Za-z0-9]{6}|v\d{7})$/;

/** The flag of each country by its name in the site's other languages: the site's own table reads French and English. */
const HOME_NATIONS = {
  "gb-eng": "Inglaterra England Inghilterra Engeland Англия",
  "gb-sct": "Escocia Schottland Scozia Schotland Шотландия",
  "gb-wls": "Gales Wales Galles Уэльс",
};
let abroad;
function flagAbroad(text) {
  abroad ??= new Map([
    ...["es", "de", "it", "nl", "pt", "ru"].flatMap((lang) => regionCodes().map((code) => [fold(regionName(code, lang)), nationalFlagCode(regionName(code, "en"))])),
    ...Object.entries(HOME_NATIONS).flatMap(([code, words]) => words.split(" ").map((word) => [fold(word), code])),
  ]);
  return abroad.get(fold(text));
}

/** The national team named in any of the site's languages, or identified, among the season's list. */
export function nationOf(nations, text) {
  if (TEAM_ID.test(text)) return nations.find((n) => n.id === text) ?? null;
  const known = nations.find((n) => sameNationalTeam(n.name, text)) ?? nations.find((n) => fold(n.name) === fold(text));
  const flag = known ? null : flagAbroad(text);
  return known ?? (flag && nations.find((n) => nationalFlagCode(n.name) === flag)) ?? null;
}
