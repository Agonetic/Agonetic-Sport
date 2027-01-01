# Le xG d'Agonetic

Un second calcul des buts attendus, fait par Agonetic à partir de ce que la base sait de chaque tir ([xg.py](../../../backend/vega/xg.py)). Il ne remplace pas le xG de la source, que le site affiche partout où elle le donne : il le double, et le supplée sur la fiche d'un match dont la source n'a pas chiffré tous les tirs.

## Ce que le modèle lit

Pour chaque tir placé sur le terrain (105 × 68 m, l'équipe attaquant vers x = 105), hors buts contre son camp :

- la **distance** au centre du but : `d = √((105 − x)² + (34 − y)²)` ;
- l'**angle** que le but occupe vu du tir : `θ = atan2(7,32 × (105 − x), (105 − x)² + (34 − y)² − 3,66²)`, ramené à 0 s'il est négatif ;
- la **partie du corps** : tête, pied, autre ;
- la **situation** : jeu courant, corner, coup de pied arrêté, contre-attaque, coup franc, touche, action individuelle.

Il ne connaît ni la position des défenseurs, ni celle du gardien, ni le type de la passe : la source, elle, les connaît.

## Le modèle

Une régression logistique : `xG = 1 / (1 + e^(−z))`, avec

`z = a + b₁·θ + b₂·d + b₃·d²/100 + b₄·θ·d/10 + tête·(b₅ + b₆·d/10) + autre partie du corps·b₇ + b₈·ln(1 + d) + poids de la situation`

Les coefficients sont ajustés sur les tirs de la base regroupés par cases (même situation, même partie du corps, même mètre de distance, même vingtième de radian d'angle). Ils sont écrits dans `agg.xg_models`, un par colonne. Un **penalty** vaut la part des penalties de la base qui ont été marqués.

**Contraintes** (version `xg-v2`, 17 novembre 2026, audit 16a ; `xg-v3`, en service depuis le 5 décembre 2026, ajoute le terme `b₈`). `b₂ ≤ 0`, `b₃ ≤ 0`, `b₆ ≤ 0`, `b₈ ≤ 0`, `b₁ ≥ 0` et `b₄ = 0` : à angle fixé, la pente de `z` en distance (`b₂ + b₃·d/50 + b₈/(1 + d) + b₆/10` pour une tête) n'est jamais positive, et `z` ne baisse jamais quand l'angle s'ouvre. Le xG ne peut donc plus remonter loin du but : les coefficients de la version 1 (ci-dessous) donnaient 0,97 % à 50 mètres et 19,4 % à 100 mètres dans l'axe. L'ajustement est une méthode de Newton à ensemble actif : les coefficients posés sur une borne y restent pendant que des pas de Newton, réduits de moitié jusqu'à baisser assez l'objectif, déplacent les autres ; un pas qui franchirait une borne s'y arrête ; le coefficient bloqué que son gradient pousse le plus vers l'intérieur est relâché quand les autres sont optimaux. Il s'arrête quand plus aucun gradient ne le demande (les conditions d'optimalité), et dit comment il a fini (`converged`, `iterations`, `objective`, `max_violation`). Un ajustement qui n'a pas convergé, ou dont les coefficients ou l'objectif ne sont pas finis, ou qui sort des contraintes, n'est jamais publié : `refresh` lève `FitFailed` avant toute écriture, et le modèle publié comme tous les xG déjà calculés restent tels quels (17 novembre 2026). Dans le calcul quotidien, ce refus est journalisé (la saison et la classe de l'erreur, jamais son texte), les autres modèles de la saison, qui ne lisent pas le xG, s'exécutent jusqu'au bout, puis l'étape de la saison est signalée en échec et réessayée une heure plus tard. Toute autre erreur du xG arrête l'étape aussitôt (17 novembre 2026, stade 4). Les mêmes cases donnent les mêmes coefficients. Quand l'optimum libre respecte les contraintes, c'est lui. Python et SQL lisent le même `z`, borné à ±30 avant la sigmoïde ; un modèle d'une autre version n'est plus lu : il est réajusté et tous les tirs sont recalculés.

Le modèle est ajusté une fois, puis de nouveau quand la base détient un quart de tirs de plus qu'à l'ajustement précédent (le rattrapage de l'historique) : tous les tirs de toutes les saisons sont alors recalculés par le nouveau modèle, pour qu'un seul modèle lise tous les tirs. Chaque jour, les tirs de la saison en cours sont recalculés avec les modèles de la saison (`agg.shot_xg`).

**Un réajustement refusé** (17 novembre 2026, étape 7). Quand ce seuil est franchi, le modèle courant n'est plus lu ; si le nouvel ajustement est refusé, rien n'est écrit, comme convenu (ni modèle ni score). Jusqu'au prochain ajustement réussi :
- les xG déjà calculés restent ;
- les tirs arrivés depuis restent sans xG d'Agonetic ;
- un tir modifié à la source garde son score précédent ;
- pendant un changement de version, les scores restent ceux de la version précédente, qui n'est plus lue.

L'étape quotidienne est signalée en échec et réessayée après son délai. Aucun ancien modèle ne sert de solution de repli dans l'intervalle : une telle politique demanderait sa propre conception et ses tests.

## Vérification sur des tirs non vus (12 novembre 2026, version 1)

Modèle ajusté sur les 387 486 tirs hors penalty de 2025/2026, jugé sur les 302 051 tirs hors penalty de 2026/2027, qu'il n'a pas vus. La perte logarithmique moyenne mesure l'erreur d'une probabilité (plus bas est mieux).

| Modèle | Perte logarithmique | Somme des xG | Buts |
| --- | --- | --- | --- |
| La même probabilité pour tous les tirs | 0,3148 | | |
| **xG d'Agonetic** | **0,2694** | 27 887 | 28 804 |
| xG de la source | 0,2530 | 29 082 | 28 804 |

Le xG d'Agonetic fait les trois quarts du chemin entre l'absence de modèle et le xG de la source. Par dixième de tirs rangés selon le xG d'Agonetic, la moyenne prévue suit la part de buts observée (de 0,015 prévu pour 0,020 observé dans le dixième le plus faible à 0,339 pour 0,336 dans le plus fort), avec une légère sous-estimation entre 0,08 et 0,18. Tir par tir, sa corrélation avec le xG de la source est de 0,83 ; sur le total d'une équipe dans un match, de 0,92.

Coefficients de cet ajustement : constante −1,375 ; angle +1,027 ; distance −0,167 ; distance² / 100 +0,155 ; angle × distance / 10 +1,467 ; tête +0,114 et tête × distance / 10 −1,374 ; autre partie du corps −0,177 ; corner −0,706 ; coup de pied arrêté −0,414 ; contre-attaque +0,510 ; coup franc +0,608 ; touche −0,478 ; action individuelle −0,377. En service, le modèle est ajusté sur toutes les saisons détenues : ses coefficients (dans `agg.xg_models`) diffèrent un peu de ceux-ci.

## Où il se lit

Sur la fiche d'un match, seulement quand la source n'a pas chiffré tous les tirs (hors buts contre son camp) : le xG d'Agonetic les lit alors tous, sous son nom, « xG Agonetic » (`xgModel`, [match-summary.js](../../../dashboard/frontend/src/services/match-summary.js)). Les deux mesures ne sont jamais mélangées dans un même match. Partout ailleurs, « xG » est celui de la source : la statistique d'équipe pour un total de match, la valeur de chaque tir pour les tirs ([modes de défaillance](../../FAILURE_MODES_MATCH_XG.md)).

Jusqu'au 24 décembre 2026, le résumé et les analyses d'un match utilisaient le xG d'Agonetic dès qu'il couvrait tous les tirs. Sur 8 731 tirs de 300 matchs de 2026/2027, celui de la source prévoit mieux les buts (perte logarithmique 0,249 contre 0,279).

## Évaluation datée et prudence

[evaluate_xg.py](../../backend/tools/evaluate_xg.py) ajuste deux fois les mêmes variables de la version courante (`xg-v3`, dont la distance logarithmique). Le rapport indique la version des variables et précise pour chaque ajustement si les contraintes sont actives (`constrained`). Le tirage des tirs synthétiques conserve les coefficients historiques de la version 1.

L’ajustement utilise les tirs strictement antérieurs à la coupure. La perte logarithmique, le score de Brier et la calibration par distance et par situation portent sur les tirs à partir de cette date. Sans heure de disponibilité des tirs, ces mesures restent rétrospectives. Une comparaison incomplète (`complete`, `status`, `failed_fits`) fournit les diagnostics de la dernière itération. Dans ce cas, l’outil écrit le rapport et renvoie le code 3. L’option `--iterations N` règle le nombre maximal de pas de Newton.

Les fichiers `vega-xg-evaluation-input/1` restent lisibles avec leurs mesures globales. La commande `--from-db` écrit la version 2 du format, avec le fournisseur des tirs de chaque match. Le rapport ajoute les effectifs, les buts, la perte et le score de Brier par fournisseur sur les tirs de test. Une origine absente est classée `unknown`. Si le compte ne peut pas lire les origines, `provider_source` vaut `unavailable`. Le fournisseur du calendrier ne permet pas de déduire celui des tirs. Les fichiers d’entrée et les rapports gardent une empreinte SHA-256.

Lors de la comparaison historique des versions 1 et 2 sur des données synthétiques (graine 7, coupure au 1ᵉʳ janvier 2025), la perte du modèle contraint était de 0,31192 contre 0,31113 pour le modèle libre. Ces chiffres ne mesurent ni la version 3 ni un gain sur les tirs réels.

## Limites

- Les tirs de la base ne remontent qu'à la saison 2021/2022 ; l'ajustement est refait à mesure que l'historique arrive.
- Sans la position des défenseurs et du gardien, le modèle ne distingue pas une occasion nette d'un tir contré depuis le même endroit.
- Un tir sans coordonnées, noté au point (0, 0) ou placé hors du terrain n'a pas de xG d'Agonetic.
