// What each figure of a player counts, in French: the other languages read the glossary. Apart from scouting.js, which
// every page carries.
import { SEASON_METRICS } from "./season-player.js";

const definitions = {
  goals: "Buts inscrits dans les performances renseignées.",
  assists: "Passes décisives attribuées.",
  xg: "Somme des probabilités de but des tirs renseignés.",
  npxg: "Buts attendus en excluant les penalties, lorsqu’ils sont renseignés.",
  xgot: "Buts attendus après placement du tir cadré.",
  xa: "Passes décisives attendues. Classées lorsqu’elles sont renseignées sur tous les matchs du joueur.",
  shots: "Tirs tentés renseignés, indépendamment de leur résultat.",
  shotsOnTarget: "Tirs cadrés renseignés.",
  touchesBox: "Ballons touchés dans la surface adverse.",
  chancesCreated: "Occasions créées.",
  bigChancesCreated: "Grosses occasions créées.",
  passesFinalThird:
    "Passes dans le dernier tiers. Ce n’est pas une mesure complète des directions de passe.",
  dribbles: "Dribbles réussis. Les observations absentes restent inconnues.",
  touches: "Ballons touchés dans les performances renseignées.",
  passesAccurate: "Passes réussies, hors observations non renseignées.",
  passesAttempted: "Passes tentées, hors observations non renseignées.",
  passAccuracy:
    "100 × somme des passes réussies / somme des passes tentées sur les mêmes observations.",
  duelsWon: "Duels gagnés.",
  duelsLost:
    "Duels perdus. Le volume dépend aussi du nombre de duels disputés.",
  duelRate:
    "100 × duels gagnés / (duels gagnés + perdus), sur les mêmes observations.",
  tackles: "Tacles.",
  interceptions: "Interceptions.",
  recoveries: "Récupérations de balle.",
  clearances: "Dégagements.",
  defensiveActions:
    "Agrégat d’actions défensives fourni dans les observations.",
  blocks: "Tirs bloqués par le joueur.",
  wasFouled: "Fautes subies : les fautes commises sur le joueur.",
  dispossessed:
    "Ballons perdus balle au pied, sur un tacle ou une pression adverse.",
  fouls: "Fautes commises par le joueur.",
  saves: "Arrêts du gardien.",
  goalsPrevented: "Buts évités, disponible sur une partie des gardiens.",
};

export const describeMetric = (key) =>
  definitions[key] || SEASON_METRICS[key]?.label;
