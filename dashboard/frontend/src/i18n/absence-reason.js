// Why a player is out, in the reader's language, from the source's English label (absence.* in public/i18n/details).
// Without React, so that a server component can name an absence too (src/server/dossier-now.js).
import { DEFAULT_LANGUAGE, normalizeLanguage } from "./config.js";

const ABSENCE_EXACT_KEYS = Object.freeze({
  "unknown injury": "absence.reason.unknownInjury",
  injury: "absence.reason.injury",
  "muscle injury": "absence.reason.muscleInjury",
  "muscular problems": "absence.reason.muscleProblems",
  "muscle problems": "absence.reason.muscleProblems",
  "muscle stiffness": "absence.reason.muscleStiffness",
  "muscle fatigue": "absence.reason.muscleFatigue",
  "sore muscles": "absence.reason.soreMuscles",
  "muscle strain": "absence.reason.strain",
  "pulled muscle": "absence.reason.strain",
  strain: "absence.reason.strain",
  "torn muscle fiber": "absence.reason.muscleTear",
  "torn muscle fibre": "absence.reason.muscleTear",
  "muscle fiber tear": "absence.reason.muscleTear",
  "muscle tear": "absence.reason.muscleTear",
  "torn muscle": "absence.reason.muscleTear",
  "partial muscle tear": "absence.reason.partialMuscleTear",
  "torn muscle bundle": "absence.reason.muscleBundleTear",
  "hairline fracture in the muscles": "absence.reason.microTear",
  "hairline crack in the muscle": "absence.reason.microTear",
  knock: "absence.reason.knock",
  "minor knock": "absence.reason.minorKnock",
  bruise: "absence.reason.contusion",
  contusion: "absence.reason.contusion",
  ill: "absence.reason.ill",
  illness: "absence.reason.illness",
  flu: "absence.reason.flu",
  "stomach flu": "absence.reason.stomachFlu",
  "gastrointestinal problems": "absence.reason.giProblems",
  cold: "absence.reason.cold",
  fever: "absence.reason.fever",
  infection: "absence.reason.infection",
  "virus infection": "absence.reason.viralInfection",
  virus: "absence.reason.viralInfection",
  quarantine: "absence.reason.quarantine",
  "food poisoning": "absence.reason.foodPoisoning",
  appendicitis: "absence.reason.appendicitis",
  fitness: "absence.reason.fitness",
  "lack of fitness": "absence.reason.fitness",
  "lack of match fitness": "absence.reason.fitness",
  rest: "absence.reason.rest",
  suspension: "absence.reason.suspension",
  "yellow card suspension": "absence.reason.yellowSusp",
  "red card suspension": "absence.reason.redSusp",
  "indirect card suspension": "absence.reason.indirectSusp",
  "personal reasons": "absence.reason.personal",
  concussion: "absence.reason.concussion",
  "cruciate ligament tear": "absence.reason.aclTear",
  "cruciate ligament rupture": "absence.reason.aclTear",
  "torn cruciate ligament": "absence.reason.aclTear",
  "cruciate ligament injury": "absence.reason.aclInjury",
  "cruciate ligament surgery": "absence.reason.aclSurgery",
  "partial damage to the cruciate ligament": "absence.reason.aclPartialInjury",
  "partial cruciate ligament tear": "absence.reason.aclPartialTear",
  "syndesmosis ligament tear": "absence.reason.syndesmosis",
  "syndesmotic ligament tear": "absence.reason.syndesmosis",
  "collateral ligament injury": "absence.reason.collateralInjury",
  "collateral ligament tear": "absence.reason.collateralTear",
  "torn ligament": "absence.reason.ligamentTear",
  "ligament injury": "absence.reason.ligamentInjury",
  "ligament tear": "absence.reason.ligamentTear",
  "torn ankle ligaments": "absence.reason.ankleLigTear",
  "ankle ligament tear": "absence.reason.ankleLigTear",
  "tendon rupture": "absence.reason.tendonRupture",
  "tendon irritation": "absence.reason.tendonIrritation",
  tendonitis: "absence.reason.tendonitis",
  tendinitis: "absence.reason.tendonitis",
  "patellar tendon problems": "absence.reason.patellarTendon",
  "meniscus tear": "absence.reason.meniscusTear",
  "torn meniscus": "absence.reason.meniscusTear",
  "tear of the lateral meniscus": "absence.reason.lateralMeniscus",
  "tear of the medial meniscus": "absence.reason.medialMeniscus",
  "meniscus injury": "absence.reason.meniscusInjury",
  "meniscus irritation": "absence.reason.meniscusIrritation",
  "bone edema": "absence.reason.boneEdema",
  "bone bruise": "absence.reason.boneEdema",
  "edema in the knee": "absence.reason.kneeEdema",
  "bone inflammation": "absence.reason.boneInflamm",
  "inflammation of pubic bone": "absence.reason.pubalgia",
  "pubic bone irritation": "absence.reason.pubalgia",
  pubalgia: "absence.reason.pubalgia",
  "inflammation of ligaments in the knee": "absence.reason.kneeLigInflamm",
  "tibial head contusion": "absence.reason.tibialContusion",
  "lung contusion": "absence.reason.lungContusion",
  "dental surgery": "absence.reason.dentalSurgery",
  surgery: "absence.reason.surgery",
  "stress fracture": "absence.reason.stressFracture",
  fracture: "absence.reason.fracture",
  hernia: "absence.reason.hernia",
  "inguinal hernia": "absence.reason.inguinalHernia",
  "herniated disc": "absence.reason.herniatedDisc",
  "sports hernia": "absence.reason.pubalgia",
  "abdominal muscle strain": "absence.reason.abdominalStrain",
  "abdominal strain": "absence.reason.abdominalStrain",
});

const ABSENCE_PARTS = [
  [["hamstring", "hamstrings"], "hamstring"],
  [["knee", "knee joint"], "knee"],
  [["ankle", "ankle joint"], "ankle"],
  [["calf", "calf muscle"], "calf"],
  [["thigh", "thigh muscle"], "thigh"],
  [["groin"], "groin"],
  [["adductor", "adductors"], "adductor"],
  [["shoulder"], "shoulder"],
  [["lower back"], "lowerBack"],
  [["back"], "back"],
  [["foot"], "foot"],
  [["hip"], "hip"],
  [["toe", "big toe"], "toe"],
  [["hand"], "hand"],
  [["wrist"], "wrist"],
  [["finger"], "finger"],
  [["thumb"], "thumb"],
  [["elbow"], "elbow"],
  [["heel"], "heel"],
  [["head"], "head"],
  [["face"], "face"],
  [["nose"], "nose"],
  [["eye"], "eye"],
  [["jaw"], "jaw"],
  [["neck"], "neck"],
  [["rib", "ribs"], "rib"],
  [["achilles tendon", "achilles"], "achilles"],
  [
    ["abdominal", "abdominal muscles", "abdominal muscle", "abdomen"],
    "abdominal",
  ],
  [["pelvis", "pelvic"], "pelvis"],
  [["leg", "lower leg"], "leg"],
  [["arm", "forearm"], "arm"],
  [["spine"], "spine"],
  [["collarbone", "clavicle"], "collarbone"],
  [["cheekbone"], "cheekbone"],
  [["metatarsal", "metatarsus"], "metatarsal"],
  [["tibia", "shin"], "tibia"],
  [["fibula"], "fibula"],
  [["meniscus"], "meniscus"],
  [["kneecap", "patella"], "patella"],
  [["chest"], "chest"],
  [["skull"], "skull"],
];
const ABSENCE_PART_MAP = new Map(
  ABSENCE_PARTS.flatMap(([names, id]) => names.map((name) => [name, id])),
);
const ABSENCE_PART_RE = [...ABSENCE_PART_MAP.keys()]
  .sort((a, b) => b.length - a.length)
  .map((name) => name.replace(/ /g, "\\s+"))
  .join("|");
const ABSENCE_HARM_RULES = [
  [`^(${ABSENCE_PART_RE}) injury$`, "injury"],
  [`^injury (?:to|of) (?:the )?(${ABSENCE_PART_RE})$`, "injury"],
  [
    `^(${ABSENCE_PART_RE}) (?:problems|problem|pain|complaint|complaints)$`,
    "pain",
  ],
  [`^(${ABSENCE_PART_RE}) (?:surgery|operation)$`, "surgery"],
  [`^surgery (?:on|to) (?:the )?(${ABSENCE_PART_RE})$`, "surgery"],
  [`^(?:broken|fractured) (${ABSENCE_PART_RE})$`, "fracture"],
  [`^(${ABSENCE_PART_RE}) (?:fracture|break)$`, "fracture"],
  [`^(?:bruised|contused) (${ABSENCE_PART_RE})$`, "contusion"],
  [`^(${ABSENCE_PART_RE}) (?:bruise|contusion|bruising)$`, "contusion"],
  [
    `^(?:bruise|contusion) (?:on|of|to) (?:the )?(${ABSENCE_PART_RE})$`,
    "contusion",
  ],
  [`^torn (${ABSENCE_PART_RE})(?: muscle)?$`, "tear"],
  [`^(${ABSENCE_PART_RE})(?: muscle)? (?:tear|rupture)$`, "tear"],
  [`^(${ABSENCE_PART_RE}) (?:strain|pull|strained)$`, "strain"],
  [`^(?:strained|pulled) (${ABSENCE_PART_RE})(?: muscle)?$`, "strain"],
  [`^(${ABSENCE_PART_RE}) sprain$`, "sprain"],
  [`^sprained (${ABSENCE_PART_RE})$`, "sprain"],
  [`^inflammation (?:in|of) (?:the )?(${ABSENCE_PART_RE})$`, "inflammation"],
  [`^(${ABSENCE_PART_RE}) inflammation$`, "inflammation"],
  [`^(${ABSENCE_PART_RE}) irritation$`, "irritation"],
  [`^(${ABSENCE_PART_RE}) edema$`, "edema"],
  [`^edema (?:in|of) (?:the )?(${ABSENCE_PART_RE})$`, "edema"],
].map(([pattern, harm]) => [new RegExp(pattern), harm]);

export function localizeAbsenceReason(
  absence,
  td,
  lang = DEFAULT_LANGUAGE,
  fallbackFr = null,
) {
  const code = normalizeLanguage(lang) || DEFAULT_LANGUAGE;
  if (code === "fr" || !td) return fallbackFr;
  const key = String(absence?.label || "")
    .trim()
    .toLowerCase()
    .replace(/\s+/g, " ");
  if (key === "corona virus" || key === "coronavirus" || key === "covid-19")
    return "Covid-19";
  if (ABSENCE_EXACT_KEYS[key]) return td(ABSENCE_EXACT_KEYS[key]);
  for (const [regex, harm] of ABSENCE_HARM_RULES) {
    const m = key.match(regex);
    if (m) {
      const partId = ABSENCE_PART_MAP.get(m[1].replace(/\s+/g, " "));
      if (partId)
        return td(`absence.harm.${harm}`, {
          part: td(`absence.part.${partId}`),
        });
    }
  }
  const kind = absence?.kind;
  if (kind === "illness") return td("absence.reason.illness");
  if (kind === "suspension") return td("absence.reason.suspension");
  if (kind === "injury") return td("absence.reason.injury");
  return td("absence.reason.unknown");
}
