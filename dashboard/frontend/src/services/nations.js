/**
 * The nation pages (/api/nations, /api/nations/{id}, /api/nations/lines; VI-18): the national teams and one nation,
 * and the words the pages give their competitions and rounds. The base names a national team in
 * English (« Spain ») or, for some Nations League teams, in French (« Italie »): the page shows
 * the French name (nationalTeamName).
 */
import { useResource, json } from "./resources.js";
import { nationalTeamLabel } from "./national-flags.js";
import { localizeCountry } from "../i18n/countries.js";
import { stageKind } from "../../../shared/tournament-stages.js";

const missing = (error) =>
  error?.status === 404 || /\bHTTP 404\b/.test(error?.message || "")
    ? null
    : Promise.reject(error);

export function useNations(season) {
  return useResource(
    `nations:${season}`,
    ({ signal } = {}) =>
      json(`/api/nations?${new URLSearchParams({ season })}`, { signal }).then(
        (body) => body?.data ?? null,
      ),
    Boolean(season),
  );
}

/** No match moves a national team's Elo by as much: past it, the scale has changed (WK-1). */
const BREAK = 100;
/** The end of an Elo history that is on one scale, the present one. */
export function sameScale(points = []) {
  const start = points.findLastIndex(
    (p, i) => i && Math.abs(p.elo - points[i - 1].elo) > BREAK,
  );
  return start < 0 ? points : points.slice(start);
}

/** One nation's shared read: its key and loader. */
const nationResource = (id, season) => [
  `nation:${id}:${season}`,
  ({ signal } = {}) =>
    json(
      `/api/nations/${encodeURIComponent(id)}?${new URLSearchParams({ season })}`,
      { signal },
    )
      .then((body) => body?.data ?? null)
      .catch(missing),
];

export function useNation(id, season) {
  return useResource(...nationResource(id, season), Boolean(id && season));
}

/**
 * The Elo since 2021 and the ranked players of the nations named, 13 at most. Their ids go in one order: the pages of
 * the strongest nations, which compare the same ones, then ask one address and share its cached answer.
 */
export function useNationLines(ids, season) {
  const nations = [...ids].sort().join();
  return useResource(
    `nation-lines:${season}:${nations}`,
    ({ signal } = {}) =>
      json(`/api/nations/lines?${new URLSearchParams({ season, nations })}`, {
        signal,
      }).then((body) => body?.data?.nations ?? []),
    ids.length > 0,
  );
}

/** A national team's name in French (the home nations and the teams of the past included). */
export const nationName = (name) => nationalTeamLabel(name) || name;

export function displayNationName(name, lang) {
  const french = nationName(name);
  return localizeCountry(french, lang) || french;
}

/** A competition's name on the page, from its edition key or its name. */
export function competitionLabel(match) {
  const key = match.edition || "",
    name = match.competition || "";
  if (/qualif|pr[ée]lim|[ée]liminatoires/i.test(key + " " + name))
    return "Qualifications";
  if (/nations-league/.test(key) || /nations-league|Nations League/i.test(name))
    return "Ligue des nations";
  if (/world-cup/.test(key) || /^World Cup/.test(name)) return "Coupe du monde";
  if (/:euro:/.test(key) || /^Euro/.test(name)) return "Euro";
  if (/afcon/.test(key) || /Afrique|Africa Cup/i.test(name)) return "CAN";
  if (/copa-america/.test(key) || /Copa Am/i.test(name)) return "Copa América";
  if (/friendl/i.test(key + name)) return "Match amical";
  return name;
}

/** A round in French: a stage of a knockout, or the group phase. */
export function roundLabel(round) {
  const r = String(round || "").trim();
  if (/^(preliminary(?: round)?|tour pr[ée]liminaire)$/i.test(r))
    return "Tour préliminaire";
  const stage = stageKind(r);
  if (stage === "group" && /^groupe?\s/i.test(r))
    return r.replace(/^group\s/i, "Groupe ");
  return (
    {
      third: "Match pour la 3e place",
      final: "Finale",
      "final-pool": "Poule finale",
      semi: "Demi-finale",
      quarter: "Quart de finale",
      r16: "8e de finale",
      r32: "16e de finale",
      group: "Phase de groupes",
    }[stage] || ""
  );
}

/** The match from the nation's side: its goals, the other's, and "V", "N", "D" or null. */
export function sideOf(match, id) {
  const home = match.home.id === id;
  const own = home ? match.homeScore : match.awayScore,
    other = home ? match.awayScore : match.homeScore;
  if (match.status !== "finished" || own == null || other == null)
    return {
      own,
      other,
      result: null,
      opponent: home ? match.away : match.home,
      home,
    };
  let result = own > other ? "V" : own < other ? "D" : "N";
  const ownPens = home ? match.homePenalties : match.awayPenalties,
    otherPens = home ? match.awayPenalties : match.homePenalties;
  if (
    result === "N" &&
    ownPens != null &&
    otherPens != null &&
    ownPens !== otherPens
  )
    result = ownPens > otherPens ? "V" : "D";
  return {
    own,
    other,
    result,
    opponent: home ? match.away : match.home,
    home,
    pens: ownPens != null && otherPens != null ? [ownPens, otherPens] : null,
  };
}

/** The last major tournament edition the nation played, with its matches oldest first. */
export const lastTournament = (nation) =>
  (nation?.tournaments || []).at(-1) || null;
