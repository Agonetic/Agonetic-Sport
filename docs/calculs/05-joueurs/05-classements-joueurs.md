# Classements joueurs

## Listes de l'annuaire

`PLAYER_RANKINGS` dans [player-leaderboard.js](../../../dashboard/frontend/src/services/player-leaderboard.js#L22), sur la saison et les compétitions sélectionnées.

| Liste | Éligibilité | Tri |
| --- | --- | --- |
| Score Agonetic (la liste par défaut) | score de la saison connu | score ↓, puis nombre de matchs ↓, puis nom |
| Buteurs | buts > 0 | buts ↓, puis xG ↓ |
| Passeurs | passes décisives > 0 | passes décisives ↓, puis xA ↓ |
| Efficaces | **buts ≥ 4** et xG > 0 sur les matchs où buts et xG sont connus | `buts − xG` de ces matchs ↓ |
| Maladroits | **xG ≥ 3** sur les matchs où buts et xG sont connus | `buts − xG` de ces matchs ↑ |

« Efficaces » et « Maladroits » mesurent la finition : un joueur qui marque 9 buts pour 5,2 xG a `+3,8` ; un joueur à 3 buts pour 6,1 xG a `−3,1`. Les seuils (4 buts, 3 xG) évitent qu'un seul but chanceux place un joueur en tête. L'éligibilité (les seuils) et l'écart portent sur les mêmes matchs, ceux où buts et xG sont connus (`stats.finishing`, voir [Agrégation](01-agregation-saison.md)) : un but d'un match sans xG n'améliore plus la finition (audit 9, 17 novembre 2026). Les colonnes « Buts » et « xG » de ces listes gardent, elles, leur propre support : un joueur peut afficher 10 buts et 2 xG avec un écart de `+2`, si 4 de ses buts seulement tombent sur les matchs dont le xG est connu (4 − 2). L'écart ne se recalcule donc pas à partir des deux colonnes.

**Le minimum de temps de jeu** (minutes de la saison, ou minutes par match en moyenne) porte sur toutes les minutes jouées. Quand la liste est triée ou filtrée par une valeur par 90 minutes ou par match, les minutes des matchs qui donnent cette valeur doivent aussi atteindre la moitié du minimum de la saison (450 pour 900), et tout le minimum par match (`measuredFigures` dans [players.mjs](../../../backend/api/src/routes/players.mjs), 30 décembre 2026) : un joueur suivi une minute sur ses 1 470 ouvrait la liste avec 540 ballons touchés par 90 minutes. La moitié, comme pour « S'il signe là » : demander le minimum entier vidait les listes d'un championnat suivi 7 journées sur 18. Un pourcentage et la note de la saison suivent cette règle sur les trois bases, un total sur aucune. Pour un pourcentage, ce sont les minutes de ses deux nombres (passes réussies et tentées, duels gagnés et perdus) : un match sans duel compte. Pour la note, ce sont les minutes des matchs notés, ceux de 20 minutes ou plus. Les buts et les passes décisives gardent le minimum sur toutes les minutes jouées. Un joueur dont la valeur n'a jamais été mesurée reste dans la liste, après les autres ; sans minimum demandé, personne n'en sort.

## Meneurs de l'accueil

Calcul en SQL dans [home.mjs](../../../backend/api/src/routes/home.mjs).

Totaux saison par joueur (matchs avec minutes > 0) : matchs, minutes, buts, passes décisives, xG et xA (**seulement s'ils couvrent tous les matchs**, sinon `null`), note Agonetic du z moyen pondéré par les minutes des matchs d’au moins 20 minutes dont le z est connu. Le club affiché est le dernier club national : un match européen ne change pas de club. Un but ou une passe décisive absents y comptent pour 0 (convention de l'accueil, antérieure à l'audit) : un xG complet ne prouve pas des buts complets. L'écart « Efficaces » / « Maladroits » de l'accueil se lit donc, comme dans l'annuaire, sur les matchs où buts et xG sont connus (`api.home_finishing_stats`), et sur ces totaux seulement à défaut, quand le xG couvre tous les matchs.

| Liste | Taille | Règle |
| --- | --- | --- |
| Buteurs | 10 | comme l'annuaire |
| Passeurs | 10 | comme l'annuaire |
| Efficaces | 8 | comme l'annuaire |
| Maladroits | 8 | comme l'annuaire |

## Joueur de la semaine

Calcul en SQL dans [home.mjs](../../../backend/api/src/routes/home.mjs) :
1. performances des matchs terminés de la semaine affichée, avec **au moins 60 minutes** et une note ;
2. pour chaque joueur, sa meilleure note de la semaine ;
3. tri par note ↓, puis buts ↓, puis nom ;
4. le joueur de la semaine est le premier issu d'un **championnat du Top 5 ou d'une coupe UEFA** ; à défaut, le premier tout court.

## Classement Ballon d'Or et Score Agonetic

- **Course au Ballon d'Or** (`/api/rankings/award`) : voir la spécification unique **[Ballon d'Or](../08-modeles-agonetic/02-ballon-dor.md)**. L'ouverture de la course sur l'accueil est décrite dans [Accueil](../06-accueil-et-matchs/01-accueil.md).
- **Score Agonetic** (`/api/rankings/level`) : voir la spécification unique **[Score Agonetic](../08-modeles-agonetic/01-score-agonetic.md)**.
