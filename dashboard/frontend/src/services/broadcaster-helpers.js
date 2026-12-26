/**
 * Lightweight broadcast country & match-eligibility helpers (OPT-5B).
 *
 * Extracted from `broadcasters.js` (~55 KiB) so hooks and finished-match pages
 * never bundle the 35-country TV rights registry unless an upcoming/live match
 * actually renders the lazy-loaded broadcaster UI.
 */

/** Canonical 3-letter country code aliases (ISO-2, ISO-3, and legacy variants -> Agonetic code). */
export const COUNTRY_ALIASES = Object.freeze({
  AR: "ARG",
  AT: "AUT",
  AU: "AUS",
  BE: "BEL",
  BR: "BRA",
  CA: "CAN",
  CH: "SUI",
  CL: "CHI",
  CN: "CHN",
  CO: "COL",
  CZ: "CZE",
  DE: "GER",
  DK: "DEN",
  DZ: "ALG",
  EG: "EGY",
  ES: "ESP",
  FI: "FIN",
  FR: "FRA",
  GB: "GBR",
  GR: "GRE",
  HR: "CRO",
  IE: "IRL",
  IL: "ISR",
  IN: "IND",
  IT: "ITA",
  JP: "JPN",
  KR: "KOR",
  MA: "MAR",
  MX: "MEX",
  NL: "NED",
  NO: "NOR",
  PL: "POL",
  PT: "POR",
  QA: "QAT",
  RO: "ROU",
  RS: "SRB",
  RU: "RUS",
  SA: "KSA",
  SE: "SWE",
  SK: "SVK",
  TN: "TUN",
  TR: "TUR",
  UA: "UKR",
  UK: "GBR",
  US: "USA",
  AE: "UAE",
  ZA: "RSA",
  ARE: "UAE",
  CHE: "SUI",
  CHL: "CHI",
  DEU: "GER",
  DNK: "DEN",
  DZA: "ALG",
  ENG: "GBR",
  GRC: "GRE",
  HRV: "CRO",
  IRE: "IRL",
  NLD: "NED",
  PRT: "POR",
  SAU: "KSA",
  SCO: "GBR",
  WAL: "GBR",
  ZAF: "RSA",
});

/** Country fallback by UI language when neither preference nor edge geo header is set. */
export const LANGUAGE_DEFAULT_COUNTRY = Object.freeze({
  fr: "FRA",
  en: "GBR",
  es: "ESP",
  de: "GER",
  it: "ITA",
  nl: "NED",
  pt: "POR",
  ru: "RUS",
});

/** Flag-icons codes for countries selectable in the broadcaster country menu. */
export const BROADCAST_COUNTRY_FLAGS = Object.freeze({
  ALG: "dz",
  ARG: "ar",
  AUS: "au",
  AUT: "at",
  BEL: "be",
  BRA: "br",
  CAN: "ca",
  COL: "co",
  CRO: "hr",
  CZE: "cz",
  DEN: "dk",
  EGY: "eg",
  ESP: "es",
  FIN: "fi",
  FRA: "fr",
  GBR: "gb",
  GER: "de",
  GRE: "gr",
  IND: "in",
  IRL: "ie",
  ITA: "it",
  JPN: "jp",
  KOR: "kr",
  KSA: "sa",
  MAR: "ma",
  MEX: "mx",
  NED: "nl",
  NOR: "no",
  POL: "pl",
  POR: "pt",
  QAT: "qa",
  ROU: "ro",
  RSA: "za",
  RUS: "ru",
  SRB: "rs",
  SUI: "ch",
  SWE: "se",
  TUN: "tn",
  TUR: "tr",
  UAE: "ae",
  UKR: "ua",
  USA: "us",
});

/** Normalize ISO-2 / ISO-3 / legacy country code to a supported broadcast Agonetic code. */
export function normalizeBroadcastCountry(code) {
  if (typeof code !== "string") return null;
  const raw = code.trim().toUpperCase();
  if (!raw || raw === "NONE" || raw === "XX" || raw === "T1") return null;
  const mapped = COUNTRY_ALIASES[raw] || raw;
  return Object.hasOwn(BROADCAST_COUNTRY_FLAGS, mapped) ? mapped : null;
}

/** True when a match is upcoming or live and therefore eligible for TV broadcast info. */
export function isBroadcastEligibleMatch(
  match,
  {
    upcoming = false,
    running = false,
    inPlayNoCore = false,
    isFinishedStatus = false,
  } = {},
) {
  if (!match || isFinishedStatus) return false;
  if (upcoming || running || inPlayNoCore) return true;
  const status = String(match.status || "").toLowerCase();
  return status === "scheduled" || status === "in_play" || status === "live";
}

/* The competitions the rights table covers (broadcasters.js, loaded on demand): the match page knows from its first
 * paint whether the channels' row will come, and holds its place. tests/match-broadcasters.test.mjs keeps the two in step. */
const COVERED = new Set(
  `l_0275VP l_0ALvwF l_0ErfuF l_0Lpz1f l_0S1uaf l_0bfbkO l_0eg6C9
   l_0jy5yE l_0uqFK8 l_1D8Xrl l_1Isor4 l_1LMdEO l_1XLtP0 l_214sqK
   l_2L6d1F l_2Mh0jT l_2WZ2tt l_38d9HA l_3FJFUl l_3hvsne l_3kyHLd
   l_3v84VE l_3xwVF2 l_3zsMpo l_45VZuL l_49Zmno l_4DWyTT l_4H43wr
   l_4MPd7x l_4QexZg l_4WFCIZ l_4d6Bwl l_v0000063 l_v0000064 l_v0000065
   l_v0000066 l_v0000076 l_v0000077 l_v0000078 l_v0000087 l_v0000088
   l_v0000089 l_v0000090 l_v0000091 l_v0000180 l_v0000236 l_v0000240
   l_v0000241 l_v0000254 l_v0000276 l_v0000279 l_v0000283 l_v0000292
   l_v0000305 l_v0000339 l_v0000340 l_v0000341 l_v0000349 l_v0000378`.split(
    /\s+/,
  ),
);

/** Whether a match will have its channels' row once the rights table is there. */
export const hasBroadcastRow = (match) =>
  Boolean(match?.broadcasts) || COVERED.has(match?.leagueId);
