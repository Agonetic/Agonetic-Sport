# Indicateurs d'équipe

Le profil club calcule 51 indicateurs, définis dans l'objet `METRICS` de [club-scout.js](../../../dashboard/frontend/src/services/club-scout.js#L1539) : les 46 décrits ici et, depuis le 7 décembre 2026, cinq moyennes par match de style sur les données physiques (distance parcourue, en course, en sprint et en marche, nombre de sprints).

## Matière première : une ligne par match

`teamRows` ([club-scout.js](../../../dashboard/frontend/src/services/club-scout.js#L1338)) produit une ligne par match **terminé** avec deux scores entiers :
- `gf`, `ga` : buts marqués et encaissés (score final) ;
- `result` (V / N / D) et `points` (3 / 1 / 0) ;
- `own` et `opp` : les statistiques d'équipe du club et de l'adversaire (`STATS`), ou `null` si les statistiques du match ne sont pas fiables ;
- `xpts` : points attendus du match (voir [xPts](../03-resultats-et-points-attendus/01-points-attendus-xpts.md)).

## Deux façons d'agréger

- **Moyenne par match** (`mean`) : moyenne des valeurs observées, les matchs sans valeur sont ignorés.
- **Rapport de sommes** (`ratio`) : `échelle × Σ numérateur / Σ dénominateur`, sur les matchs où les deux termes sont connus. Un taux n'est jamais une moyenne de taux par match.

**Base de calcul** (17 novembre 2026, audit 8). Chaque indicateur lit ses propres termes et se calcule sur les matchs qui les connaissent tous ; il dit sur combien de matchs il repose (`count`, `coverage` de la cohorte). Une valeur absente n'est jamais un 0, et un xG que l'indicateur ne lit pas n'écarte aucun match : la possession, les passes ou les duels ne dépendent plus des xG. Un rapport entre deux statistiques ou deux camps (territoire, duels, PPDA…) additionne ses deux termes sur les mêmes matchs. Jusqu'au 17 novembre, tous les indicateurs sauf les points, les buts et les matchs sans encaisser passaient par le filtre `has` (les deux xG connus). Les moyennes de xG pour et contre en font partie : chacune repose désormais sur les matchs qui connaissent le xG de son camp, et non plus sur ceux qui connaissent les deux. Leur support a changé ; la différence de xG se lit sur les champs appariés (`pairedXgDelta`, `pairedXgDeltaPerMatch`), jamais en soustrayant ces deux moyennes.

**Sens.** `better = 1` : plus haut est meilleur ; `−1` : plus bas est meilleur (le centile est inversé) ; `0` : indicateur de style, sans bon ou mauvais côté.

## Résultats

| Indicateur | Formule | Sens |
| --- | --- | --- |
| Points / match | moyenne des points (tous les matchs) | + |
| xPts / match | moyenne des xPts | + |

## Attaque

| Indicateur | Formule | Sens |
| --- | --- | --- |
| Buts marqués / match | moyenne de `gf` (tous les matchs) | + |
| xG / match | moyenne de xG | + |
| xG hors penalty / match | moyenne de npxG | + |
| xG en jeu ouvert / match | moyenne de `expected_goals_open_play` | + |
| Grosses occasions / match | moyenne de `big_chance` | + |
| Tirs / match | moyenne de `total_shots` | + |
| Tirs cadrés / match | moyenne de `ShotsOnTarget` | + |
| xG par tir (hors penalty) | Σ npxG / Σ (tirs − penalties tentés), sur les matchs dont les penalties sont comptés (ci-dessous) | + |
| Tirs dans la surface | 100 × Σ tirs dans la surface / Σ tirs | + |
| Ballons dans la surface / match | moyenne de `touches_opp_box` | + |

## Finition et gardien

| Indicateur | Formule | Sens |
| --- | --- | --- |
| Finition (buts − xG) / match | moyenne de `gf − contre son camp adverses − xG` | + |
| Buts évités par le gardien / match | moyenne de `xGOT adverse, penalties compris − (ga − contre son camp du club)` | + |
| Conversion des tirs | 100 × Σ (`gf` − contre son camp adverses) / Σ tirs | + |
| xG cadrés (xGOT) / match | moyenne de xGOT | + |
| Qualité de frappe (xGOT − xG) / match | moyenne de `xGOT, penalties compris − xG` du club, sur les matchs qui connaissent ces deux termes (le xG adverse n'est pas lu) | + |

**Penalties et contre son camp.** Ils sont établis, jamais déduits (audit 15e, 15f), par une seule vue que lisent le calculateur et l'API (`agg.match_scoring`, migration 132 ; étape 8 du 17 novembre 2026) :
- les **contre son camp** d'un match se lisent sur ses événements de but (hors séance de tirs au but), quand ils ont été lus : chacun porte son indicateur « contre son camp » et l'équipe créditée du but, et ils redonnent exactement le score de chaque camp. Le score courant de l'événement n'est pas lu : la source l'enregistre tantôt après le but, tantôt avant. Sinon, les deux camps sont inconnus. Un 0–0 dont les événements ont été lus classe 0 et 0 ;
- les **penalties tentés** d'un camp se comptent sur la liste de tirs complète du match, réconciliée avec ses statistiques (les tirs de chaque camp hors contre son camp), son score (le tir d'un contre son camp porte l'équipe de son auteur et compte pour l'autre camp) et ces contre son camp ; chaque tir du camp a une situation. Sinon, le nombre est inconnu et le match sort de « xG par tir » : un xG égal au npxG ne prouve aucun penalty manqué.

**xGOT et penalties.** La source donne le xGOT d'un camp **sans ses penalties** : il égale la somme des xGOT de ses autres tirs sur 32 des 33 camps vérifiés (matchs de Rennes et de Monaco des deux dernières saisons où un penalty a été cadré, 1er janvier 2027). Son xG et les buts les comptent. « Buts évités par le gardien » et « qualité de frappe » ajoutent donc le xGOT des penalties du camp, lu sur ses tirs par la même vue (`penalty_xgot_home`, `penalty_xgot_away`, migration 363 ; `penaltyXgot` dans les fiches de match). Il vaut 0 quand le camp n'en a pas tiré ; il est inconnu, et le match sort des deux indicateurs, quand les tirs du match n'ont pas été lus, qu'un tir est celui d'une autre équipe, qu'un tir du camp est sans situation ou qu'un penalty cadré est sans xGOT. Il ne demande pas que la liste ait autant de tirs que la statistique, comme le nombre de penalties tentés : depuis fin novembre 2026 la liste en compte souvent plus. Avant cette correction, chaque penalty encaissé était compté en entier contre le gardien : −0,54 but par match pour Rennes en 2026/2027, au lieu de −0,29. « xG cadrés (xGOT) / match » reste la valeur de la source.

Les tirs ne disent jamais qu'un but est ordinaire : en production, l'indicateur d'un but ordinaire est vide, jamais « faux » (2026 : 991 contre son camp, 31 632 vides, aucun « faux »). La règle de l'étape 7, qui l'exigeait, ne classait que les matchs sans but. Mesurée le 17 novembre 2026, la nouvelle règle classe 98,9 % des matchs de 2026 qui ont des tirs, 98,8 % de ceux qui ont un but. Seul un match avec un but peut échouer (environ 1 % : des événements qui ne redonnent pas le score) ; ce léger biais est consigné, pas corrigé. Pour les penalties s'y ajoutent environ 0,35 % de matchs où tirs et événements ne s'accordent pas sur un contre son camp.

Les tirs d'une **séance de tirs au but** (`period` « penalties » dans les fiches intégrées, « Penalties » dans la forme du fournisseur) ne sont pas des tirs du match : leurs buts ne sont pas dans le score et aucune statistique d'équipe ne les compte. Ils sont écartés de la classification des buts, du comptage des penalties, des catégories de tirs et des cartes, comme le fait le serveur ; un penalty tiré pendant le match reste un penalty (17 novembre 2026, étape 5).

**Cohortes lues en résumé.** Chaque fiche de match des lectures du club, du championnat (`detail=summary`) et du référentiel européen porte, pour chaque camp, ses contre son camp reçus (`ownGoalsFor`) et ses penalties tentés (`penaltyAttempts`), nuls quand ils sont inconnus, jamais 0 par défaut. xG par tir, finition, gardien et conversion se mesurent donc pareillement pour le club et pour chaque autre club de la référence ; rangs, centiles, phase « finition » et indice Agonetic reviennent. Le référentiel européen ne lit ni xGOT ni npxG : le gardien et l'xG par tir de ses clubs restent inconnus, sauf pour le club du dossier, mesuré sur sa propre lecture complète, sur les matchs de sa ligne (jamais ceux d'une autre compétition), sur une copie (la cohorte en cache n'est pas modifiée).

Tant que moins de 5 clubs de la référence sont mesurés, ces quatre indicateurs n'ont ni rang, ni centile, ni médiane de référence : jamais « 1er sur 1 », ni la valeur du club présentée comme la médiane du championnat. Les totaux de saison de l'onglet avancé multiplient la moyenne par le nombre de matchs sur lesquels elle repose (chantier VI-22).

## Défense

| Indicateur | Formule | Sens |
| --- | --- | --- |
| Buts encaissés / match | moyenne de `ga` (tous les matchs) | − |
| xG concédés / match | moyenne du xG adverse | − |
| xG concédés hors penalty / match | moyenne du npxG adverse | − |
| Tirs concédés / match | moyenne des tirs adverses | − |
| Grosses occasions concédées / match | moyenne des grosses occasions adverses | − |
| Ballons adverses dans la surface / match | moyenne de `touches_opp_box` adverse | − |
| Tirs cadrés concédés / match | moyenne des tirs cadrés adverses | − |
| xG concédés en jeu ouvert / match | moyenne du xG adverse en jeu ouvert | − |
| Matchs sans encaisser | 100 × matchs avec `ga = 0` / matchs (tous les matchs) | + |

## Contrôle et territoire

| Indicateur | Formule | Sens |
| --- | --- | --- |
| Possession | moyenne de `BallPossesion` (%) | style |
| Passes / match | moyenne de `passes` | style |
| Passes adverses / match | moyenne des passes adverses | style |
| Passes réussies | 100 × Σ passes réussies / Σ passes | + |
| Territoire (field tilt) | 100 × Σ passes du club dans le camp adverse / Σ (passes du club + de l'adversaire dans le camp adverse) | + |
| Part des ballons dans les surfaces | 100 × Σ ballons du club dans la surface adverse / Σ (ceux du club + ceux de l'adversaire) | + |
| Jeu long | 100 × Σ longs ballons réussis / Σ passes réussies | style |
| Centres réussis / match | moyenne de `accurate_crosses` | style |

## Duels et actions défensives

| Indicateur | Formule | Sens |
| --- | --- | --- |
| Passes adverses par action défensive (clé `ppda`) | Σ passes adverses dans leur propre moitié / Σ (tacles + interceptions + fautes du club) | style |
| Tacles + interceptions (ajusté poss.) | moyenne par match de `(tacles + interceptions) × 50 / (100 − possession)` | style |
| Duels gagnés | 100 × Σ duels gagnés du club / Σ (duels gagnés du club + de l'adversaire) | + |
| Duels aériens gagnés | 100 × Σ aériens gagnés du club / Σ (aériens gagnés du club + de l'adversaire) | + |
| Fautes / match | moyenne de `fouls` | style |

Le **PPDA** (*passes allowed per defensive action*) mesure combien de passes l'adversaire peut jouer avant une action défensive. C'est une **approximation** : le fournisseur ne donne pas la zone des actions défensives, donc toutes les actions défensives du match comptent, pas seulement celles dans la moitié adverse.

Depuis le 22 novembre 2026, les pages l'affichent sous le nom **« Passes adverses par action défensive »** et non plus « PPDA (approx.) » : comme toutes les actions défensives comptent, ses valeurs (≈ 4 à 8 en Europe) sont bien plus basses que le PPDA publié ailleurs (≈ 8 à 15), et le nom PPDA invitait à les comparer. La clé (`ppda`, `ppda_approx` en base) et le calcul ne changent pas. Le PPDA de la fiche match, fourni par la source, garde son nom.

Depuis le 2 janvier 2027, ce chiffre ne juge plus un club : il reste dans le tableau « Statistiques » et dans « Évolution », sans bon ni mauvais sens, et n'entre plus dans l'indice, les tags, les axes de style, la roue, la comparaison ni la carte des styles. Comme il compte toutes les actions défensives et pas l'endroit où elles ont lieu, il récompense une équipe qui défend beaucoup dans sa surface : en Ligue 1 2026/2027, le PSG y était dernier des 31 clubs du référentiel alors qu'il est premier pour les ballons gagnés près du but adverse (126 matchs). Une vraie mesure du pressing demande les ballons gagnés dans le dernier tiers, que la fiche de la saison d'un club ne reçoit pas encore.

L'**ajustement à la possession** ramène le volume défensif à une possession adverse de 50 % : avec 60 % de possession (40 % pour l'adversaire), 20 actions deviennent 20 × 50 / 40 = 25.

## Coups de pied arrêtés

| Indicateur | Formule | Sens |
| --- | --- | --- |
| xG sur CPA / match | moyenne de `expected_goals_set_play` | + |
| xG concédés sur CPA / match | moyenne du xG adverse sur CPA | − |
| Part des CPA dans les xG | 100 × Σ xG sur CPA / Σ xG | style |
| Corners / match | moyenne de `corners` | + |
| Corners concédés / match | moyenne des corners adverses | − |

## Discipline

| Indicateur | Formule | Sens |
| --- | --- | --- |
| Cartons jaunes / match | moyenne de `yellow_cards` | − |
| Cartons rouges | **total** de la saison (pas une moyenne) ; inconnu si aucun match ne le renseigne, 0 s'il est renseigné à 0 (N6) | − |

## Côté serveur

Les centiles des clubs de la base (`agg.team_percentiles`, que lit la similarité des clubs) et la saison publiée (`api.team_season`) suivent les mêmes règles depuis le 17 novembre 2026 ([club_indicators.py](../../../backend/vega/club_indicators.py), version `club-indicators-v2`, puis `v3` le 1er janvier 2027 pour le xGOT des penalties, migration 363 ; migration 131 ; nouveau relevé N1) :
- chaque indicateur compte les matchs sur lesquels il repose (`covered_matches`), au lieu de tous les matchs du club : un axe connu sur 3 matchs sur 8 ne passe plus un seuil de 5 ;
- 13 indicateurs lisent un support apparié, rempli par le calcul des saisons (`pair_*` de `agg.team_season_stats`) : xG par tir, tirs dans la surface, finition, gardien, conversion, territoire, part des ballons dans les surfaces, jeu long, PPDA, actions défensives ajustées, duels, duels aériens, part des CPA. Les 33 autres gardent leur formule ;
- les penalties se comptent sur la liste `core.shots` complète et réconciliée du match (couverture des tirs `ok`, séance de tirs au but exclue) ; les contre son camp, sur ses événements de but (couverture `ok`) lus dans l'ordre du score, chacun montant le score d'un camp d'un but jusqu'au score final, chaque but portant son indicateur de contre son camp ;
- la qualité de frappe (`placement_sum`, `placement_matches`) repose sur les matchs qui connaissent le xG et le xGOT du club, penalties compris, sans le xG adverse, qu'elle ne lit pas (17 novembre 2026, étape 5) ;
- `api.team_season` garde ses 783 colonnes, leurs noms, leur ordre et leurs types ; les 37 colonnes `pair_*` s'ajoutent à la fin.

Le site et le serveur ne lisent pas les contre son camp à la même source (la liste des tirs pour l'un, les événements pour l'autre) : leurs couvertures peuvent différer. L'indicateur « actions défensives ajustées » garde aussi deux définitions déjà distinctes avant l'audit : moyenne par match côté site, moyenne de saison ajustée par la possession de la saison côté serveur.

## Moyenne glissante

La tendance xG pour / contre ([ClubScoutUI.jsx](../../../dashboard/frontend/src/components/ClubScoutUI.jsx#L951)) utilise `rollingMeans` : moyenne des 5 derniers matchs dont les deux xG sont connus ; au début de saison, voir [Dynamique des xG](05-etats-de-match-tirs-et-effectif.md#dynamique-des-xg).

## Résumé club des autres pages

La fiche match (« Forme avant le match ») et l'effectif utilisent `clubSummary` ([club-analysis.js](../../../dashboard/frontend/src/services/club-analysis.js#L157)), plus simple : bilan V / N / D, points, buts, matchs sans encaisser (domicile, extérieur, total), puis moyennes par match de 17 statistiques (xG pour et contre, différence de xG, tirs pour et contre, tirs cadrés, possession, passes, passes réussies, ballons dans la surface, corners, duels, aériens, tacles, interceptions, dégagements, arrêts). Ici, une statistique est moyennée sur les seuls matchs où elle est observée, indépendamment du xG. L'annuaire des clubs ([clubs.mjs](../../../backend/api/src/routes/clubs.mjs)) n'en calcule en SQL que le bilan et les xG pour et contre.
