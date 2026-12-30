# Valeurs absentes et fiabilité

## Absent n'est pas zéro

Une mesure que le fournisseur ne donne pas reste `null`. Elle n'est remplacée par 0 que dans un cas, décrit plus bas (« Zéros omis par le fournisseur ») : quand la base sait que le fournisseur publie cette mesure pour le match. Partout ailleurs :
- `number()` dans [normalize.py](../../../backend/vega/normalize.py#L70) garde `null` tel quel et refuse les booléens et les nombres non finis ;
- les agrégats ne comptent une valeur que si elle est un nombre fini (`isNumber`, `finiteSql` côté SQL) ;
- un total « saison » conserve, pour chaque mesure, le **nombre de matchs observés** (`count`) et les **minutes de ces matchs** (`minutes`).

Conséquence : pour un joueur de 10 matchs dont le xG n'est renseigné que sur 8, le xG total est la somme des 8, le « par 90 » divise par les minutes de ces 8 matchs, et le joueur n'est pas classé sur cette mesure au niveau saison (couverture incomplète, voir [Centiles et cohortes](../05-joueurs/02-centiles-et-cohortes.md)).

## Zéros suspects (règle de l'ancien backend)

Certains matchs arrivaient avec des tirs et des passes tous à zéro alors que le match avait eu lieu. L'ancien backend, supprimé le 10 novembre 2026, déclarait un match suspect quand les trois conditions étaient réunies ; le collecteur actuel n'a pas repris cette règle :

1. aucun tir dans la liste des tirs ;
2. les périodes de tirs sont absentes **ou** le score total est supérieur à 0 ;
3. `total_shots` **et** `accurate_passes` valent 0 pour les deux équipes.

Effets d'alors :
- statistiques individuelles d'action → `null`, sauf `minutes`, `goals`, `assists` (enregistrés indépendamment) ;
- statistiques d'équipe → `null`, sauf cartons jaunes et rouges ;
- `coverage.teamStatsReliable = false` et `coverage.playerStats = false` ;
- avertissement affiché sur le match.

Aujourd'hui, `coverage.teamStatsReliable` est faux quand les statistiques d'équipe du match n'ont pas été reçues ([match-record.mjs](../../../backend/api/src/match-record.mjs)). Tous les calculs d'équipe ignorent un match dont `teamStatsReliable === false` (`teamRows` dans [club-scout.js](../../../dashboard/frontend/src/services/club-scout.js#L1338), `clubSummary` dans [club-analysis.js](../../../dashboard/frontend/src/services/club-analysis.js#L157)).

## Zéros jamais mesurés : le xG de certains matchs de coupe

Le fichier qui donne le xG de ces matchs (`opta_player_xmetrics`, panna) écrit 0 quand il n'a rien mesuré : 0 xG et 0 xA pour les deux équipes et tous leurs joueurs, quel que soit le score. Relevé du 30 décembre 2026 sur les trois coupes européennes : 257 des 740 matchs terminés de 2026/2027, 280 sur 961 en 2025/2026, 161 sur 769 en 2024/2025, presque tous des tours de qualification.

**La règle** ([measured-xg.js](../../../dashboard/frontend/src/services/measured-xg.js)). Un xG à 0 pour les **deux** équipes n'est pas une mesure, sauf si leurs tirs ont été comptés et valent 0. Ni le score, ni l'issue du modèle (`[0, 1, 0]` pour tout 0–0 d'xG), ni quelques tirs comptés ne prouvent le contraire : la source n'a alors qu'un tir par but. Une seule équipe à 0, à côté d'un xG de l'autre, garde son zéro : c'est presque toujours une équipe sans tir. La source a pourtant écrit le xG de 91 matchs d'août 2023 à partir de leurs seuls buts ; le site ne peut pas les reconnaître, l'import le peut (il n'y lit presque aucune passe).

Le site l'applique en lisant l'API, une fois pour toutes les pages : ces matchs, leurs joueurs et leurs statistiques ont alors la forme d'un match sans xG. Les buts et les passes décisives, eux, restent sûrs : dans ces matchs la source nomme les buteurs et les passeurs, et personne d'autre. Les moyennes que l'API calcule elle-même (classements de joueurs, clubs européens) comptent ces zéros tant que la base les garde.

## Zéros omis par le fournisseur

PitchAPI n'écrit pas toujours ses zéros. Relevé du 12 novembre 2026 sur les saisons 2025/2026 et 2026/2027 (24 768 matchs dont les joueurs sont mesurés, 151 éditions) :
- le xG, le npxG, le xGOT, le xA et les grosses occasions créées ne sont **jamais** écrits à zéro : un joueur qui n'a pas tiré n'a pas « 0 xG » mais « rien » ;
- les tirs, les duels, les passes dans le dernier tiers et les fautes subies sont écrits à zéro dans quatre matchs sur dix, laissés vides dans les autres ;
- les buts, les passes décisives, les dribbles, les centres, les longs ballons, les ballons touchés dans la surface ont les deux formes dans un même match ;
- les passes, les tacles, les interceptions, les dégagements, les récupérations et les fautes sont toujours écrits.

Lu comme une valeur inconnue, un zéro omis retirait la mesure à tout joueur ayant un match sans (règle de couverture ci-dessus) : un attaquant resté un match sans tirer n'avait plus de xG « complet », donc ni centile ni indice de rôle sur cette mesure.

**La règle** (migration `068_blank_zeros.sql`, table `agg.match_zeros` : une ligne par match, une colonne par mesure). Un vide vaut zéro quand :
1. la ligne du joueur est **mesurée** (ses ballons touchés sont renseignés) ;
2. et le match **montre la mesure** pour au moins un de ses joueurs mesurés ;
3. ou l'édition la montre quelque part et le match est **complet** : il montre chacune des mesures témoins que l'édition montre (xG, xA, tirs cadrés, duels gagnés, occasions créées). Ces témoins ne manquent à aucun match quand le fournisseur les publie ; une mesure assez rare pour manquer à un match entier (une grosse occasion, un hors-jeu, une erreur menant à un but) reçoit ses zéros par cette voie.

Ce qui reste vide :
- une mesure que l'édition ne publie pas : npxG, xGOT et xA dans 68 éditions sur 151, tirs cadrés dans 65, grosses occasions créées dans 66, xG dans 3 ;
- les matchs joués avant que le fournisseur ne commence à publier une mesure (une édition des 151 a commencé en cours de saison) ;
- une ligne non mesurée ;
- les mesures physiques, lues comme avant.

Les 43 mesures concernées sont listées dans `ZERO_STATS` (et les trois du gardien dans `KEEPER_ZERO_STATS`) ([metric_catalog.py](../../../backend/vega/metric_catalog.py)). Les lignes du fournisseur (`core.player_match_stats`) ne sont pas modifiées : le zéro est rendu à la lecture, par `api.player_appearances` (fiche joueur, matchs), `api.home_player_matches` (accueil), `agg.refresh_player_list` (listes et cohortes) et le calculateur des lignes saison (`agg.player_season_stats`). Le classement de puissance applique la même idée dans son propre calcul (`restore_zeros` dans [power.py](../../../backend/vega/power.py)).

**Les gardiens** (migration `070_keeper_zeros.sql`). Relevé du 12 novembre 2026 sur les 49 664 lignes mesurées de gardiens titulaires des deux saisons : le fournisseur écrit leurs zéros pour les arrêts, les sorties, les dégagements du poing et les buts encaissés (aucun vide dans les éditions qui publient ces mesures). Il laisse vides deux mesures quand le gardien n'a eu aucun tir cadré à arrêter : le **xGOT subi** et les **buts évités**. Un gardien resté un match sans tir cadré n'avait donc plus de buts évités « complets », donc pas de rang : en 2026/2027, 184 des 764 gardiens d'au moins 450 minutes d'une édition qui publie la mesure, d'abord ceux des clubs qui concèdent le moins de tirs.

La ligne de statistiques ne porte pas le poste : le gardien est le poste 11 de la feuille de match. Pour lui, dans une ligne mesurée d'un match où `agg.match_zeros` dit que la mesure est montrée (même règle, trois colonnes de plus) :
- le xGOT subi et les buts évités valent zéro quand sa ligne ne montre **ni arrêt ni but encaissé** ;
- les penalties arrêtés valent zéro (lignes saison du calculateur).

Un vide à côté d'un arrêt ou d'un but encaissé reste vide (le fournisseur n'a pas valorisé ce tir), comme ceux d'un gardien entré en jeu (sa ligne de feuille de match n'a pas de poste) et des éditions qui ne publient pas ces mesures (68 sur 151).

Conséquences :
- **xA** : classé comme les autres mesures, là où il est observé sur tous les matchs du joueur. Le profil d'**une performance** le laisse toujours de côté (`RANKED` dans [shared/player-profile.js](../../../dashboard/shared/player-profile.js#L105)) ;
- **grosses occasions créées** : même règle ; l'ancien [point d'attention n° 9](../07-limites/02-points-d-attention.md) est levé pour les éditions qui les publient.

## Le cas « aucun tir »

Quand un joueur n'a tenté aucun tir (`shots === 0`), le fournisseur laisse `xg` et `shotsOnTarget` vides. Depuis la migration 068 (section précédente), l'API rend son 0 au xG partout où son match a un xG : l'agrégation saison compte ce match pour 0, et le profil d'**une performance** le lit tel quel. Relevé du 30 décembre 2026 : sur 23 858 joueurs sans tir lus dans des matchs qui ont un xG, aucun xG vide : 23 841 à 0, et 17 au-dessus de 0 malgré leur décompte de tirs.

Un xG resté vide à côté de `shots === 0` est donc un xG que personne n'a mesuré, et il reste vide (XG-10 dans [FAILURE_MODES_MATCH_XG.md](../../FAILURE_MODES_MATCH_XG.md)). Le profil le remettait à 0 jusqu'au 30 décembre 2026 : dans un match européen dont la source ne connaît que les buts, le passeur décisif arrive avec 0 tir et un ballon touché en 90 minutes, et sa fiche disait « xG 0,00 ».

Le profil ne restaure plus que les tirs cadrés (`withoutShots` dans [shared/player-profile.js](../../../dashboard/shared/player-profile.js#L58), même règle dans [performance.mjs](../../../backend/api/src/routes/performance.mjs)).

## Matchs et scores pris en compte

- Un match compte s'il est `finished` et si les deux scores sont des entiers ≥ 0.
- Un doublon de match est fusionné par identifiant ; la version terminée l'emporte (`clubMatchIndex`, `standingsFromFixtures`).
- Un joueur « joue » un match s'il a des minutes numériques **> 0**. Un remplaçant inscrit qui n'entre pas n'est pas un match joué ; des minutes inconnues sont comptées à part (`unknownMinutes`).
- Un même match n'est compté qu'une fois par joueur (`seen.has(row.matchId)`).

## Couverture affichée

Chaque match porte des drapeaux de couverture (`coverage`) : `players`, `playerStats`, `grades`, `xg`, `xa`, `shots`, `teamStatsReliable`, nombre de joueurs inscrits, ayant joué, notés. Les pages les utilisent pour afficher « n / m tirs renseignés » ou « matchs dont la chronologie des buts est complète » plutôt que d'extrapoler.
