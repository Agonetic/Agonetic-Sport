/**
 * What each value of the site is, in one short sentence, by the name it is shown under: the
 * « i » beside it (components/Hint.jsx). No formula here: the method page and
 * docs/calculs hold the calculations.
 */

const recordedAbsences =
  "Absences relevées sur les 12 derniers mois, y compris les suspensions et les absences de cause inconnue.";

const TERMS = {
  /* ------------------------------------------------------------ general */
  matchs: "Nombre de matchs disputés.",
  "matchs joués": "Matchs où il est entré en jeu.",
  minutes: "Minutes jouées.",
  "minutes jouées": "Minutes jouées.",
  "buts · pd": "Buts marqués et passes décisives.",
  "min. par but ou pd": "Minutes jouées par but ou passe décisive.",
  "moyenne des centiles":
    "Moyenne de ses centiles sur les statistiques comparées.",
  "b · pd": "Buts marqués et passes décisives.",
  "note agonetic":
    "Note de la saison sur 10 pour les matchs notés où il a joué au moins 20 minutes. Un match ordinaire vaut 5,0.",
  note: "Note sur 10 du match : 5,0 correspond à un match ordinaire.",
  "tirs (cadrés)": "Tirs tentés, et entre parenthèses ceux qui étaient cadrés.",
  touches: "Ballons touchés.",
  "remises en touche": "Remises en jeu depuis la ligne de touche.",
  cadrés: "Tirs qui allaient au but (arrêtés ou marqués).",
  "indice agonetic":
    "Score Agonetic sur 100 : ce qu'il apporte, corrigé du niveau où il joue ; 100 est le meilleur de la saison.",
  "niveau actuel":
    "Score Agonetic sur 100 de la saison : ce qu'il apporte, corrigé du niveau où il joue.",
  "club actuel": "Club où il joue aujourd'hui.",
  centile:
    "Part des joueurs comparables qu'il dépasse : à 90, il fait mieux que 90 % d'entre eux.",

  /* ------------------------------------------------------- player facts */
  âge: "Âge aujourd'hui, et date de naissance.",
  taille: "Taille du joueur.",
  "pied fort": "Pied avec lequel il joue le plus.",
  "fin de contrat": "Date de fin de son contrat avec son club.",
  nationalité: "Pays qu'il représente.",
  poste: "Poste du joueur sur le match ou la période.",
  sélection: "Matchs et buts avec son équipe nationale.",
  "temps de jeu":
    "Part des minutes de son équipe qu'il a jouées sur la sélection.",
  "valeur marchande": "Prix de transfert estimé.",
  "postes occupés": "Répartition des minutes par poste cette saison.",
  disponibilité: recordedAbsences,
  absences: recordedAbsences,
  "d'arrêt cumulé": "Semaines d'absence additionnées sur les 12 derniers mois.",
  "matchs en club": "Matchs en club sur sa carrière connue.",
  "minutes en club": "Minutes en club sur sa carrière connue.",

  /* -------------------------------------------------- player statistics */
  buts: "Buts marqués (hors buts contre son camp).",
  "passes décisives": "Dernière passe avant un but d'un coéquipier.",
  "buts attendus · xg":
    "Buts qu’un joueur moyen aurait marqués avec les mêmes tirs.",
  xg: "Buts attendus pour un joueur moyen avec les mêmes tirs.",
  "xg hors penalty": "Buts attendus sans les penalties.",
  "xg cadrés · xgot":
    "Valeur des tirs cadrés selon leur placement dans le but.",
  xgot: "Valeur des tirs cadrés selon leur placement dans le but.",
  "passes décisives attendues · xa":
    "Valeur des occasions créées par ses passes.",
  xa: "Valeur des occasions créées par ses passes.",
  tirs: "Tirs tentés, cadrés ou non.",
  "tirs cadrés": "Tirs qui allaient au but (arrêtés ou marqués).",
  "ballons dans la surface": "Ballons touchés dans la surface adverse.",
  "occasions créées": "Passes suivies d'un tir d'un coéquipier.",
  occasions: "Passes suivies d'un tir d'un coéquipier.",
  "grosses occasions créées":
    "Passes offrant une occasion très nette à un coéquipier.",
  "grosses occasions": "Occasions très nettes, où le but est le plus probable.",
  "passes dans le dernier tiers":
    "Passes réussies dans le tiers adverse du terrain.",
  "passes dernier tiers": "Passes réussies dans le tiers adverse du terrain.",
  "dribbles réussis": "Duels balle au pied où il a passé son adversaire.",
  "ballons touchés": "Nombre de fois où il a touché le ballon.",
  "passes réussies": "Passes arrivées à un coéquipier.",
  "passes tentées": "Passes tentées, réussies ou non.",
  "précision des passes": "Part de ses passes arrivées à un coéquipier.",
  "duels gagnés": "Duels gagnés au sol ou dans les airs.",
  "duels perdus": "Duels perdus au sol ou dans les airs.",
  tacles: "Tacles réussis pour reprendre le ballon.",
  interceptions: "Passes adverses coupées.",
  récupérations: "Ballons repris à l'adversaire.",
  dégagements: "Ballons éloignés de sa surface.",
  "actions défensives":
    "Tacles, interceptions, dégagements et tirs bloqués réunis.",
  "tirs bloqués": "Tirs adverses contrés.",
  "fautes subies": "Fautes commises sur lui.",
  "ballons perdus":
    "Ballons perdus balle au pied, sur un tacle ou une pression.",
  "fautes commises": "Fautes qu'il a commises.",
  arrêts: "Tirs cadrés arrêtés par le gardien.",
  "buts évités":
    "Buts qu'un gardien a empêchés par rapport à la valeur des tirs cadrés qu'il a reçus.",

  /* ---------------------------------------------------- player profile */
  "profil statistique":
    "Ses centiles par 90 minutes face aux joueurs du même poste.",
  "scores par compétence":
    "Moyenne sur 100 de ses centiles dans chaque famille de statistiques.",
  finition: "Ses tirs et ses buts, et ce qu'il en fait face aux occasions.",
  création: "Les occasions qu'il crée pour les autres.",
  progression:
    "Ce qu'il fait avancer le ballon : dribbles, passes vers l'avant.",
  passe: "Volume et précision de ses passes.",
  défense: "Ce qu'il fait sans le ballon : tacles, interceptions, duels.",
  "sécurité de balle": "Ballons perdus et fautes : moins il en a, mieux c'est.",
  gardien: "Arrêts et buts évités.",
  "présence offensive":
    "Profil selon les xG, les tirs et les ballons touchés dans la surface adverse.",
  percussion:
    "Profil selon les dribbles réussis, les ballons touchés dans la surface adverse et les occasions créées.",
  récupération: "Rôle de récupérateur : tacles, interceptions, ballons repris.",
  construction: "Rôle de relanceur : volume et précision des passes.",
  "défense de surface":
    "Profil selon les dégagements, les tirs bloqués et les duels gagnés.",
  "points forts": "Ses statistiques aux centiles les plus élevés.",
  "forme récente": "Sa note sur 10 lors de ses derniers matchs.",
  "profil de jeu":
    "Zones de jeu et types de frappe selon ses actions et ses tirs.",

  /* ---------------------------------------------------------- physical */
  "distance parcourue": "Distance courue par 90 minutes.",
  "distance en course": "Distance courue à allure rapide par 90 minutes.",
  "distance en sprint": "Distance courue en sprint par 90 minutes.",
  "distance en marche": "Distance parcourue en marchant.",
  sprints: "Nombre de sprints par 90 minutes.",
  physique:
    "Distances parcourues par allure et nombre de sprints issus du suivi optique.",
  "vitesse de pointe": "Sa vitesse maximale, médiane de ses matchs suivis.",
  "matchs complets": "Matchs où il a joué 90 minutes ou plus.",
  "repos médian": "Nombre médian de jours de repos entre deux matchs joués.",
  "enchaînements courts":
    "Matchs joués trois jours ou moins après le précédent.",
  "28 derniers jours": "Minutes jouées sur 28 jours, dernier match inclus.",
  "minutes par match": "Ses minutes de chaque match, dans l'ordre.",
  "indicateurs physiques":
    "Distances et sprints par 90 minutes et médiane des vitesses de pointe des matchs suivis.",
  "vitesse de pointe par match": "Sa vitesse maximale à chaque match suivi.",
  "distance par allure":
    "Sa distance par 90 minutes, répartie entre sprint, course et le reste.",
  "résultats et attendus":
    "Points et buts réels face à ce que les occasions laissaient espérer.",
  "buts par période": "Buts marqués et encaissés par quart d'heure de jeu.",
  "états de match":
    "Ce que le club fait selon le score : mener, égaliser, réagir.",
  "profil d'âge de l'effectif": "Minutes jouées par tranche d'âge.",
  "suivi physique":
    "Distances et vitesses relevées par le suivi optique des matchs.",
  "charge de matchs": "Son temps de jeu et sa récupération entre les matchs.",

  /* --------------------------------------------------------------- club */
  classement: "Place au classement du championnat.",
  bilan: "Victoires, nuls et défaites.",
  xpts: "Points attendus : les points que les occasions des deux équipes laissaient espérer.",
  "xpts / match":
    "Points attendus par match : ce que les occasions des deux équipes laissaient espérer.",
  forme: "Résultats des derniers matchs, le plus récent à droite.",
  "indice agonetic club":
    "Note sur 100 du club : la moyenne de ses centiles dans chaque phase de jeu.",
  attaque: "Les occasions qu'il se crée.",
  contrôle: "Le ballon et le terrain qu'il tient.",
  "duels et actions défensives":
    "Les duels qu'il gagne, ses tacles et ses interceptions.",
  "coups de pied arrêtés":
    "Ce qu'il crée et concède sur corners et coups francs.",
  "finition et gardien":
    "Ses buts face à ses occasions, et les buts que son gardien évite.",
  "valeur estimée": "Valeur de transfert estimée de tout l’effectif.",
  "âge moyen": "Âge moyen des joueurs de l'effectif.",
  "âge pondéré": "Âge moyen, chaque joueur compté selon ses minutes jouées.",
  effectif: "L'effectif du club aujourd'hui.",
  points: "Points au classement : 3 par victoire, 1 par nul.",
  pts: "Points au classement : 3 par victoire, 1 par nul.",
  "points / match": "Points pris en moyenne par match.",
  j: "Nombre de matchs disputés.",
  mj: "Nombre de matchs disputés.",
  g: "Victoires.",
  n: "Matchs nuls.",
  d: "Défaites.",
  bp: "Buts marqués.",
  bc: "Buts encaissés.",
  "diff.": "Différence entre buts marqués et encaissés.",
  diff: "Différence entre buts marqués et encaissés.",
  réel: "Place réelle au classement.",
  écart: "Points pris moins points attendus selon les occasions.",
  "rang aux xpts": "Rang selon les points attendus.",
  "points · xpts": "Points pris et points attendus selon les occasions.",
  "buts · xg": "Buts marqués et buts attendus selon les occasions.",
  "encaissés · xg contre": "Buts encaissés et buts attendus de l’adversaire.",
  "toutes compétitions": "Bilan dans chaque compétition jouée cette saison.",
  "buts marqués / match": "Buts marqués en moyenne par match.",
  "buts encaissés / match": "Buts encaissés en moyenne par match.",
  "xg en jeu ouvert": "Valeur des occasions hors coups de pied arrêtés.",
  "xg par tir (hors penalty)": "Valeur moyenne d’un tir hors penalty.",
  "tirs dans la surface": "Part des tirs pris dans la surface.",
  "tirs du match dans la surface": "Nombre de tirs tentés dans la surface.",
  "finition (buts − xg)": "Buts hors CSC moins buts attendus.",
  "buts évités par le gardien":
    "Buts que son gardien a empêchés par rapport à la valeur des tirs cadrés reçus.",
  "conversion des tirs": "Part des tirs qui finissent en but.",
  "xg concédés": "Valeur des occasions laissées à l'adversaire.",
  "xg concédés hors penalty": "Valeur des occasions adverses hors penalty.",
  "tirs concédés": "Tirs adverses.",
  "grosses occasions concédées":
    "Occasions très nettes laissées à l'adversaire.",
  "ballons adverses dans la surface":
    "Ballons touchés par l'adversaire dans sa surface.",
  "tirs cadrés concédés": "Tirs adverses cadrés.",
  "xg concédés en jeu ouvert":
    "Valeur des occasions adverses hors coups de pied arrêtés.",
  "passes adverses": "Passes de l'adversaire.",
  "xg cadrés (xgot)":
    "Valeur des tirs cadrés selon leur placement dans le but.",
  "qualité de frappe (xgot − xg)":
    "Ce que la précision des frappes ajoute à la valeur des occasions.",
  "matchs sans encaisser": "Part des matchs sans but encaissé.",
  "sans encaisser": "Matchs sans but encaissé.",
  possession: "Part du temps où son équipe a le ballon.",
  passes: "Passes tentées.",
  "territoire (field tilt)":
    "Part de domination territoriale de chaque équipe sur ce match.",
  "part des ballons dans les surfaces":
    "Part des ballons touchés dans les deux surfaces qui sont les siens.",
  "jeu long (part des longs ballons)":
    "Part des longs ballons parmi les passes réussies.",
  "centres réussis": "Centres arrivés à un coéquipier.",
  "passes adverses par action défensive":
    "Passes adverses dans leur moitié par action défensive, sur tout le terrain. Ce chiffre ne dit pas si l'équipe presse.",
  "tacles + interceptions (ajusté poss.)":
    "Tacles et interceptions, corrigés du temps passé sans le ballon.",
  "duels aériens gagnés": "Duels de la tête gagnés.",
  fautes: "Fautes commises.",
  "xg sur coups de pied arrêtés":
    "Valeur des occasions sur corners et coups francs.",
  "xg concédés sur cpa":
    "Valeur des occasions concédées sur corners et coups francs.",
  "part des cpa dans les xg":
    "Part de ses occasions qui viennent de coups de pied arrêtés.",
  corners: "Corners obtenus.",
  "corners concédés": "Corners concédés.",
  "cartons jaunes": "Cartons jaunes reçus.",
  "cartons rouges": "Cartons rouges reçus.",
  "diff. xg / match":
    "Par match, valeur des occasions créées moins celle des occasions concédées.",
  "xg pour": "Valeur des occasions créées.",
  "xg contre": "Valeur des occasions concédées.",
  "joueurs utilisés": "Joueurs entrés en jeu au moins une fois.",
  "minutes des 11 plus utilisés":
    "Part des minutes jouées par les onze joueurs les plus utilisés.",
  "titulaires reconduits":
    "Titulaires gardés en moyenne d'un match au suivant.",
  "compositions connues": "Matchs dont on connaît la composition.",

  /* ---------------------------------------------------- table headers */
  b: "Buts marqués.",
  pd: "Passes décisives.",
  "passes déc.": "Passes décisives.",
  min: "Minutes jouées.",
  "min.": "Minutes jouées.",
  "tit.": "Matchs commencés comme titulaire.",
  "min / b+pd":
    "Minutes jouées en moyenne pour chaque but ou passe décisive : plus c'est bas, plus il est décisif.",
  médiane:
    "Valeur du milieu : la moitié des comparés fait mieux, l'autre moins bien.",
  "centile au poste":
    "Part des joueurs du même poste qu'il dépasse : à 90, il fait mieux que 90 % d'entre eux.",
  "position dans la cohorte": "Où il se situe parmi les joueurs du même poste.",
  v: "Victoires.",
  "v-n-d": "Victoires, nuls et défaites.",
  "pts / m": "Points pris par match.",
  "pts / match": "Points pris par match.",
  "pts projetés": "Points attendus en fin de saison selon la projection.",
  "xpts / m": "Points attendus par match.",
  "écart / m": "Points réels moins points attendus, par match.",
  "champ. réel · xpts":
    "Place au classement réel, puis au classement selon les occasions.",
  "rang européen": "Place parmi les clubs européens.",
  coefficient: "Points au classement européen des clubs.",
  contribution: "Ce que le match a apporté à son score Agonetic.",
  importance: "Enjeu du match : un match décisif compte davantage.",
  "xg + xa": "Buts attendus et passes décisives attendues réunis.",
  "xg agonetic": "Buts attendus calculés par le modèle d'Agonetic.",
  "agonetic (cote juste)":
    "Cote selon la probabilité calculée par Agonetic, sans marge.",
  dribbles: "Dribbles réussis.",
  "tirs pour": "Tirs de l'équipe.",
  "tirs contre": "Tirs adverses.",
  encaissés: "Buts encaissés.",
  jours: "Jours d'absence.",
  "matchs manqués": "Matchs de son équipe pendant son absence.",
  "matchs renseignés": "Matchs dont les statistiques sont connues.",
  participation:
    "Part du temps de jeu de son équipe où il était sur le terrain.",
  "statut du joueur":
    "Statut sur la feuille de match, y compris les remplaçants non utilisés.",
  pairs: "Joueurs du même poste retenus pour la comparaison.",
  "total club": "Somme avec ses clubs.",

  /* ----------------------------------------------------- match figures */
  "possession moyenne (%)": "Part moyenne du temps avec le ballon par match.",
  "ballons dans la surface adverse": "Ballons touchés dans la surface adverse.",
  "ballons gagnés au milieu":
    "Ballons repris à l'adversaire au milieu du terrain.",
  "ballons gagnés dans le tiers offensif":
    "Ballons repris à l'adversaire près de son but : la trace d'un pressing haut.",
  "ballons gagnés dans son tiers":
    "Ballons repris à l'adversaire près de son propre but.",
  "duels au sol gagnés": "Duels balle au sol gagnés.",
  "entrées dans la surface":
    "Ballons amenés dans la surface adverse, par une passe ou une course.",
  "entrées dans le dernier tiers":
    "Ballons amenés dans le tiers adverse du terrain.",
  "grosses occasions manquées":
    "Occasions très nettes qui n'ont pas fini au fond.",
  "hors-jeu": "Hors-jeu signalés.",
  "montants touchés": "Tirs sur le poteau ou la barre.",
  "passes dans le camp adverse": "Passes jouées dans la moitié adverse.",
  "passes dans son camp": "Passes jouées dans sa propre moitié.",
  "passes longues réussies": "Longs ballons arrivés à un coéquipier.",
  "tirs contrés": "Tirs bloqués par un adversaire avant le but.",
  "tirs hors surface": "Tirs pris de l'extérieur de la surface.",
  "tirs non cadrés": "Tirs à côté ou au-dessus du but.",
  pressing: "Ce que l'équipe fait pour reprendre le ballon haut.",
  discipline: "Cartons reçus par chaque équipe.",
  "passes par action":
    "Passes enchaînées en moyenne avant de perdre le ballon ou de tirer : plus c'est haut, plus le jeu est construit.",
  "attaques directes": "Attaques menées vite vers le but, en peu de passes.",
  "réussite des passes": "Part des passes arrivées à un coéquipier.",
  "passes vers l'avant":
    "Passes qui font nettement avancer le ballon vers le but adverse.",
  "courses vers l'avant":
    "Courses balle au pied qui font nettement avancer le ballon.",
  "actions menant à un tir":
    "Les deux dernières actions (passe, dribble, faute subie) avant un tir.",
  "actions menant à un but": "Les deux dernières actions avant un but.",
  "passes clés": "Passes suivies d'un tir.",
  ppda: "Passes adverses permises avant chaque action défensive : plus c'est bas, plus le pressing est intense.",
  "ballons repris haut": "Ballons repris à l'adversaire près de son but.",
  "repris dans les 5 s":
    "Ballons repris dans les cinq secondes après les avoir perdus : le contre-pressing.",
  "valeur offensive": "Ce que ses actions ont ajouté aux chances de marquer.",
  "valeur défensive":
    "Ce que ses actions ont retiré aux chances adverses de marquer.",
  "valeur des actions":
    "Ce que toutes ses actions ont changé aux chances de marquer et d'encaisser.",
  "réseaux de passes":
    "Position moyenne de chaque joueur et passes échangées, jusqu'au premier changement.",
  "zones d'activité":
    "Où l'équipe, ou un joueur, a touché le ballon pendant le match.",
  "tacles + interc.": "Tacles et interceptions réunis.",

  /* --------------------------------------------------------- rankings */
  elo: "La cote monte si le résultat dépasse le niveau attendu et baisse dans le cas inverse.",
  "niveau du championnat":
    "Force moyenne des clubs du championnat sur une échelle commune à tous les championnats.",
  "note /10": "Note sur 10 du match : 5,0 correspond à un match ordinaire.",
  "note / match":
    "Note sur 10 pondérée par les minutes jouées dans les matchs notés où il a joué au moins 20 minutes.",
  "note du match":
    "Note du match sur 10 par rapport au poste (5,0 est un match ordinaire).",
  "score agonetic":
    "Niveau global du joueur sur 100 : combine sa production sur le terrain et le niveau des compétitions disputées.",
  "force club":
    "Niveau global du club sur 100 issu du classement Elo des rencontres officielles.",
  "profil tactique":
    "Moyenne des centiles des indicateurs disponibles par phase de jeu.",
  "médiane des clubs":
    "Valeur du milieu après tri, ou moyenne des deux valeurs centrales.",
  "centile du club":
    "Pourcentage des clubs qui font moins bien, plus la moitié des ex æquo.",
  "défense du club":
    "xG, grosses occasions, touches dans la surface et tirs concédés par le club.",
  "buts par système":
    "Buts marqués puis encaissés avec ce système, buts contre son camp compris.",
  "suivi de la période": "Total de l’équipe sur la période sélectionnée.",
  "suivi du club": "Moyenne de l’équipe par match avec suivi physique.",
  "profil par rôle":
    "Positionnement descriptif du joueur en centiles sur les grands axes de son rôle.",
};

const SUFFIXES = [
  [" / match", " En moyenne par match."],
  [" / 90 min", " Par 90 minutes jouées."],
  [" /90", " Par 90 minutes jouées."],
];

const norm = (label) =>
  String(label || "")
    .normalize("NFC")
    .replace(/[’`]/g, "'")
    .replace(/\s+/g, " ")
    .replace(/\s*:\s*$/, "")
    .trim()
    .toLowerCase();

/** The sentence for a value's name, or null when the glossary does not hold it. */
export function explain(label, translated = null) {
  const key = norm(label);
  if (!key) return null;
  const dict = translated?.terms;
  const lookup = (k) => (dict && dict[k]) || TERMS[k] || null;
  const direct = lookup(key);
  if (direct) return direct;
  const suffixMap = translated?.suffixes;
  for (const [suffix, frTail] of SUFFIXES) {
    if (key.endsWith(suffix)) {
      const base = lookup(key.slice(0, -suffix.length).trim());
      const tail = (suffixMap && suffixMap[suffix]) || frTail;
      if (base)
        return /[.!?]$/.test(base) ? `${base}${tail}` : `${base}.${tail}`;
    }
  }
  return null;
}

export const glossaryTerms = () => Object.keys(TERMS);
