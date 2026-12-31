import { EUROPE_FOCUS } from "../../../shared/competition-scope.js";
import { regionName } from "../i18n/region-names.js";
import { seasonLabel } from "./format.js";

// A calendar-year season and its archive bucket describe the same edition.
// Keep the provider's season identifier for fixture requests.
export function mergeCompetitionSeasons(provider = [], archived = []) {
  const represented = new Set(provider.map(seasonLabel));
  return [
    ...new Set([
      ...provider,
      ...archived.filter((season) => !represented.has(seasonLabel(season))),
    ]),
  ]
    .sort()
    .reverse();
}

/**
 * The season a competition's page opens on: the site's, or the last one that has started when the site is on its own
 * default. From January to June a calendar-year league plays in the season after it.
 */
export function openingSeason(competition, manifest, season, today) {
  const seasons = competition?.seasons || [];
  const started = (value) =>
    manifest?.seasons
      ?.find((item) => item.id === seasonLabel(value))
      ?.chunks.some(
        (item) =>
          item.leagueId === competition.id && item.meta?.startDate <= today,
      );
  return (
    (season === manifest?.defaultSeason &&
      seasons.find((value) => seasonLabel(value) > season && started(value))) ||
    seasons.find((value) => seasonLabel(value) === season) ||
    seasons[0] ||
    season
  );
}

/** Index the archive once for the whole directory. Its first country corrects the provider's label. */
export function competitionDirectory(catalog, seasons) {
  const countries = new Map();
  const editions = new Map();
  for (const season of seasons) {
    for (const chunk of season.chunks) {
      const id = chunk.leagueId;
      for (const item of chunk.competitions || []) {
        if (item.id && item.country && !countries.has(item.id))
          countries.set(item.id, item.country);
      }
      const league = chunk.competitions?.find((item) => item.id === id);
      const years =
        league?.seasons || chunk.meta?.catalogSeasons || chunk.meta?.seasons;
      if (!years?.length) continue;
      if (!editions.has(id)) editions.set(id, new Set());
      for (const year of years) editions.get(id).add(year);
    }
  }
  return catalog.map((item) => ({
    ...item,
    country: countries.get(item.id) || item.country,
    seasons: mergeCompetitionSeasons(item.seasons || [], [
      ...(editions.get(item.id) || []),
    ]),
  }));
}

export const FEATURED_LEAGUE_IDS = EUROPE_FOCUS.slice(0, 7).map(
  (item) => item.id,
);
export const FEATURED_EUROPE_IDS = EUROPE_FOCUS.slice(7).map((item) => item.id);
export const ARMENIAN_PREMIER = "l_v0000260";
/** FIFA / UEFA / competition-selector 3-letter codes -> ISO-3166-1 alpha-2. */
export const CODE_TO_ISO2 = Object.freeze({
  ARG: "AR",
  AUS: "AU",
  AUT: "AT",
  BEL: "BE",
  BOL: "BO",
  BRA: "BR",
  CAN: "CA",
  CHI: "CL",
  CHN: "CN",
  COL: "CO",
  CRO: "HR",
  CYP: "CY",
  CZE: "CZ",
  DEN: "DK",
  DEU: "DE",
  ECU: "EC",
  EGY: "EG",
  ESP: "ES",
  FIN: "FI",
  FRA: "FR",
  GBR: "GB",
  GER: "DE",
  GRE: "GR",
  IND: "IN",
  IRE: "IE",
  IRL: "IE",
  ISL: "IS",
  ISR: "IL",
  ITA: "IT",
  JPN: "JP",
  KAZ: "KZ",
  KOR: "KR",
  KSA: "SA",
  LVA: "LV",
  MAR: "MA",
  MEX: "MX",
  NED: "NL",
  NLD: "NL",
  NOR: "NO",
  NZL: "NZ",
  PAR: "PY",
  PER: "PE",
  POL: "PL",
  POR: "PT",
  QAT: "QA",
  ROU: "RO",
  RSA: "ZA",
  RUS: "RU",
  SEN: "SN",
  SRB: "RS",
  SUI: "CH",
  SVK: "SK",
  SVN: "SI",
  SWE: "SE",
  THA: "TH",
  TUN: "TN",
  TUR: "TR",
  UAE: "AE",
  UKR: "UA",
  URU: "UY",
  USA: "US",
  VEN: "VE",
  ALG: "DZ",
  CIV: "CI",
  NGA: "NG",
  BUL: "BG",
  HUN: "HU",
  BIH: "BA",
  MKD: "MK",
  ALB: "AL",
  MNE: "ME",
  GEO: "GE",
  ARM: "AM",
  AZE: "AZ",
  BLR: "BY",
  EST: "EE",
  LTU: "LT",
  LUX: "LU",
  MLT: "MT",
  MDA: "MD",
  KOS: "XK",
  CRC: "CR",
  HON: "HN",
  PAN: "PA",
  JAM: "JM",
});

export const COUNTRY_NAMES = {
  ARG: "Argentine",
  AUS: "Australie",
  AUT: "Autriche",
  BEL: "Belgique",
  BOL: "Bolivie",
  BRA: "Brésil",
  CAN: "Canada",
  CHI: "Chili",
  CHN: "Chine",
  COL: "Colombie",
  CRO: "Croatie",
  CYP: "Chypre",
  CZE: "Tchéquie",
  DEN: "Danemark",
  ECU: "Équateur",
  EGY: "Égypte",
  ENG: "Angleterre",
  ESP: "Espagne",
  FIN: "Finlande",
  FRA: "France",
  GER: "Allemagne",
  GRE: "Grèce",
  IND: "Inde",
  INT: "International",
  "INT-2": "Europe",
  IRL: "Irlande",
  IRE: "Irlande",
  ISL: "Islande",
  ISR: "Israël",
  ITA: "Italie",
  JPN: "Japon",
  KAZ: "Kazakhstan",
  KOR: "Corée du Sud",
  KSA: "Arabie saoudite",
  LVA: "Lettonie",
  MEX: "Mexique",
  NED: "Pays-Bas",
  NOR: "Norvège",
  PAR: "Paraguay",
  PER: "Pérou",
  POL: "Pologne",
  POR: "Portugal",
  QAT: "Qatar",
  ROU: "Roumanie",
  RSA: "Afrique du Sud",
  RUS: "Russie",
  SCO: "Écosse",
  SRB: "Serbie",
  SUI: "Suisse",
  SVK: "Slovaquie",
  SVN: "Slovénie",
  SWE: "Suède",
  THA: "Thaïlande",
  TUR: "Turquie",
  UAE: "Émirats arabes unis",
  UKR: "Ukraine",
  USA: "États-Unis",
  VEN: "Venezuela",
  WAL: "Pays de Galles",
  UEFA: "Europe",
  // The other confederations, for their competitions (cup-catalog.js).
  CONMEBOL: "Amérique du Sud",
  CONCACAF: "Amérique du Nord et centrale",
  CAF: "Afrique",
  AFC: "Asie",
};
export const countryLabel = (country) =>
  COUNTRY_NAMES[country] || country || "International";
export const competitionCountry = (competition) =>
  FEATURED_EUROPE_IDS.includes(competition.id)
    ? "UEFA"
    : competition.country ||
      competition.country_code ||
      competition.countryCode ||
      "";
// The archive can omit the country from both the catalogue and match summaries.
// Use the domestic competition's stable id, independent of its seasons and clubs.
// These display names do not change provider keys or the scope of country filters.
const archiveRegions = {
  l_v0000180: "FR",
  [ARMENIAN_PREMIER]: "AM",
  l_v0000263: "AT",
  l_v0000264: "AZ",
  l_v0000265: "AZ",
  l_v0000266: "BE",
  l_v0000267: "BA",
  l_v0000268: "MA",
  l_v0000269: "BG",
  l_v0000270: "BG",
  l_v0000284: "HR",
  l_v0000285: "RO",
  l_v0000286: "CY",
  l_v0000287: "CZ",
  l_v0000288: "DK",
  l_v0000294: "GI",
  l_v0000295: "GR",
  l_v0000302: "IL",
  l_v0000303: "KZ",
  l_v0000304: "XK",
  l_v0000305: "ENG",
  l_v0000308: "MK",
  l_v0000309: "HU",
  l_v0000310: "MT",
  l_v0000311: "MA",
  l_v0000313: "NZ",
  l_v0000314: "NZ",
  l_v0000316: "PL",
  l_v0000319: "CH",
  l_v0000320: "RS",
  l_v0000321: "SK",
  l_v0000323: "SI",
  l_v0000325: "FI",
  l_v0000326: "ES",
  l_v0000327: "SE",
  l_v0000329: "PT",
  l_v0000330: "FR",
  l_v0000331: "TN",
  l_v0000332: "TN",
  l_v0000333: "TN",
  l_v0000334: "TR",
  l_v0000335: "AE",
  l_v0000336: "AE",
  l_v0000343: "UA",
};
export function competitionCountryLabel(competition) {
  const country = competitionCountry(competition);
  const region = archiveRegions[competition.id];
  if (region && (!country || (region === "AM" && country === "ARM")))
    return regionName(region, "fr") || countryLabel(region);
  return countryLabel(country);
}
const countryOrder = new Intl.Collator("fr", {
  sensitivity: "base",
  numeric: true,
});
/** Shared by native filters, the home picker and both archive catalogues. */
export function orderedCompetitions(competitions) {
  return [...competitions].sort(
    (a, b) =>
      countryOrder.compare(
        competitionCountryLabel(a),
        competitionCountryLabel(b),
      ) ||
      countryOrder.compare(a.name || "", b.name || "") ||
      countryOrder.compare(a.id || a.folder || "", b.id || b.folder || ""),
  );
}
export function orderedFeatured(catalog, ids = FEATURED_LEAGUE_IDS) {
  const byId = new Map(catalog.map((item) => [item.id, item]));
  return ids.map((id) => byId.get(id)).filter(Boolean);
}

// Keep the grouped catalogue and league pyramids, with the same country A-Z
// order used by competition selectors.
const LEAGUE_ORDER = {
  INT: ["World Cup"],
  UEFA: ["Champions League", "Europa League", "Conference League"],
  ENG: ["Premier League", "Championship", "League One", "League Two"],
  GER: ["Bundesliga", "2. Bundesliga", "3. Liga"],
  FRA: ["Ligue 1", "Ligue 2"],
  ESP: ["LaLiga", "LaLiga2"],
  ITA: ["Serie A", "Serie B"],
  NED: ["Eredivisie", "Eerste Divisie"],
  BEL: ["First Division A", "Challenger Pro League"],
  SUI: ["Super League", "Challenge League"],
  DEN: ["Superligaen"],
  TUR: ["Super Lig", "1. Lig"],
  BRA: ["Serie A", "Serie B", "Paulista A1"],
  KSA: ["Saudi Pro League"],
  USA: ["MLS", "USL Championship"],
};

/**
 * Whether a league is its country's top flight: the head of the known league
 * pyramid, or the country's only league in the catalogue.
 */
export function isTopFlight(competition, catalog = []) {
  if (!competition || competition.source) return false;
  const country = competitionCountry(competition);
  if (
    !country ||
    [
      "UEFA",
      "INT",
      "INT-2",
      "FIFA",
      "CONMEBOL",
      "CONCACAF",
      "CAF",
      "AFC",
    ].includes(country)
  )
    return false;
  const pyramid = LEAGUE_ORDER[country];
  if (pyramid)
    return countryOrder.compare(pyramid[0], competition.name || "") === 0;
  const leagues = catalog.filter(
    (item) => competitionCountry(item) === country && !item.source,
  );
  return leagues.length === 1 && leagues[0].id === competition.id;
}

/** Group an already-filtered catalogue; limit preserves first-paint ordering. */
export function competitionGroups(catalog, limit = Infinity) {
  const groups = new Map();
  for (const competition of catalog) {
    const country = competitionCountry(competition);
    const key = country || "unknown";
    if (!groups.has(key))
      groups.set(key, {
        key,
        country,
        label: country ? countryLabel(country) : "Autres compétitions",
        competitions: [],
      });
    groups.get(key).competitions.push(competition);
  }
  const ordered = [...groups.values()].sort(
    (a, b) =>
      countryOrder.compare(a.label, b.label) ||
      countryOrder.compare(a.key, b.key),
  );
  let remaining = Math.max(0, limit);
  return ordered.flatMap((group) => {
    const priorities = LEAGUE_ORDER[group.country] || [];
    function rank(competition) {
      const index = priorities.findIndex(
        (name) => countryOrder.compare(name, competition.name || "") === 0,
      );
      return index < 0 ? Number.MAX_SAFE_INTEGER : index;
    }
    group.competitions.sort(
      (a, b) =>
        rank(a) - rank(b) ||
        countryOrder.compare(a.name || "", b.name || "") ||
        countryOrder.compare(a.id || "", b.id || ""),
    );
    const visible = group.competitions.slice(0, remaining);
    remaining -= visible.length;
    return visible.length ? [{ ...group, competitions: visible }] : [];
  });
}
