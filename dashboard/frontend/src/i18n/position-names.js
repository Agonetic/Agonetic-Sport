import {
  DEFAULT_LANGUAGE,
  SUPPORTED_LANGUAGES,
  normalizeLanguage,
} from "./config.js";

const CARD_POSITIONS = Object.freeze({
  "avant-centre": [
    "Avant-centre",
    "Centre-forward",
    "Delantero centro",
    "Mittelstürmer",
    "Centravanti",
    "Spits",
    "Centroavante",
    "Центрфорвард",
  ],
  ailier: [
    "Ailier",
    "Winger",
    "Extremo",
    "Flügelspieler",
    "Ala",
    "Buitenspeler",
    "Ponta",
    "Вингер",
  ],
  "ailier / milieu offensif": [
    "Ailier / milieu offensif",
    "Winger / Attacking mid",
    "Extremo / Mediapunta",
    "Flügel / Off. Mittelfeld",
    "Ala / Trequartista",
    "Buitenspeler / Aanv. middenvelder",
    "Ponta / Meia-atacante",
    "Вингер / АПЗ",
  ],
  "milieu offensif": [
    "Milieu offensif",
    "Attacking midfielder",
    "Mediapunta",
    "Offensives Mittelfeld",
    "Trequartista",
    "Aanvallende middenvelder",
    "Meia-atacante",
    "Атакующий полузащитник",
  ],
  "milieu excentré": [
    "Milieu excentré",
    "Wide midfielder",
    "Interior de banda",
    "Äußerer Mittelfeldspieler",
    "Esterno di centrocampo",
    "Flankmiddenvelder",
    "Meia pelos lados",
    "Фланговый полузащитник",
  ],
  "milieu central": [
    "Milieu central",
    "Central midfielder",
    "Centrocampista",
    "Zentrales Mittelfeld",
    "Centrocampista",
    "Centrale middenvelder",
    "Meio-campista",
    "Центральный полузащитник",
  ],
  "milieu défensif": [
    "Milieu défensif",
    "Defensive midfielder",
    "Pivote",
    "Defensives Mittelfeld",
    "Mediano",
    "Verdedigende middenvelder",
    "Volante",
    "Опорный полузащитник",
  ],
  "défenseur central": [
    "Défenseur central",
    "Centre-back",
    "Defensa central",
    "Innenverteidiger",
    "Difensore centrale",
    "Centrale verdediger",
    "Zagueiro",
    "Центральный защитник",
  ],
  latéral: [
    "Latéral",
    "Full-back",
    "Lateral",
    "Außenverteidiger",
    "Terzino",
    "Back",
    "Lateral",
    "Крайний защитник",
  ],
  "latéral / piston": [
    "Latéral / piston",
    "Full-back / Wing-back",
    "Lateral / Carrilero",
    "Außenverteidiger / Schienenspieler",
    "Terzino / Esterno",
    "Back / Wingback",
    "Lateral / Ala",
    "Крайний защитник",
  ],
  gardien: [
    "Gardien",
    "Goalkeeper",
    "Portero",
    "Torwart",
    "Portiere",
    "Doelman",
    "Goleiro",
    "Вратарь",
  ],
  "gardien de but": [
    "Gardien de but",
    "Goalkeeper",
    "Portero",
    "Torwart",
    "Portiere",
    "Doelman",
    "Goleiro",
    "Вратарь",
  ],
  attaquant: [
    "Attaquant",
    "Forward",
    "Delantero",
    "Stürmer",
    "Attaccante",
    "Aanvaller",
    "Atacante",
    "Нападающий",
  ],
  milieu: [
    "Milieu",
    "Midfielder",
    "Centrocampista",
    "Mittelfeldspieler",
    "Centrocampista",
    "Middenvelder",
    "Meio-campista",
    "Полузащитник",
  ],
  défenseur: [
    "Défenseur",
    "Defender",
    "Defensa",
    "Verteidiger",
    "Difensore",
    "Verdediger",
    "Defensor",
    "Защитник",
  ],
});

const POSITION_ALIASES = Object.freeze({
  centre_forward: "avant-centre",
  winger: "ailier",
  attacking_midfielder: "milieu offensif",
  central_midfielder: "milieu central",
  defensive_midfielder: "milieu défensif",
  centre_back: "défenseur central",
  full_back: "latéral",
  goalkeeper: "gardien",
  forward: "attaquant",
  midfielder: "milieu",
  defender: "défenseur",
});

export function langIndex(lang = DEFAULT_LANGUAGE) {
  return SUPPORTED_LANGUAGES.indexOf(
    normalizeLanguage(lang) || DEFAULT_LANGUAGE,
  );
}

export function cardPosition(raw, lang = DEFAULT_LANGUAGE) {
  if (!raw) return "";
  const key = String(raw).trim().toLowerCase();
  const position = Object.hasOwn(POSITION_ALIASES, key)
    ? POSITION_ALIASES[key]
    : key;
  return Object.hasOwn(CARD_POSITIONS, position)
    ? CARD_POSITIONS[position][langIndex(lang)]
    : raw;
}
