# États de match, tirs et effectif

## États de match

`gameStates` dans [club-game-states.js](../../../dashboard/frontend/src/services/club-game-states.js), affiché par `GameState` ([ClubScoutUI.jsx](../../../dashboard/frontend/src/components/ClubScoutUI.jsx#L1335)).

**Matchs retenus** : seulement ceux dont la chronologie des buts (tirs `isGoal` + contre son camp) **reproduit exactement le score final** et donne **la minute de chaque but**. Un contre son camp compte pour l'équipe adverse du tireur. Un but sans minute n'est pas un but à la minute 0 : son match n'a pas de chronologie connue (17 novembre 2026, VI-22). Les autres matchs sont ignorés, et la page indique combien de matchs ont une chronologie complète. Un match sans aucun tir est lu dans ses événements de but, que `/api/read/club` joint alors au match (`goals`) et qui nomment l'équipe créditée ; les mêmes conditions s'appliquent (25 décembre 2026, section 94 des [modes de défaillance](../09-audit-2026-11/FAILURE_MODES.md)). Sans aucun match retenu, le temps en tête, à égalité et mené est inconnu (« — »), pas 0 %.

Les buts sont ordonnés par mi-temps, puis minute, puis minute ajoutée. L'horloge d'un but s'arrête à 45 en première mi-temps, ajoute le temps additionnel en seconde (90+3 → 93), sauf si le match est allé en prolongation (90), et va jusqu'à 120 en prolongation.

**Durées (audit 14, corrigé le 5 décembre 2026, PR #408).** Jusque-là, `minute + minute ajoutée / 100` ordonnait les buts sans donner de durée : une minute du temps additionnel ou de la prolongation comptait comme une fraction de minute. L'horloge retenue n'est pas celle que proposait l'audit (temps additionnel et prolongation sans durée). Contrat et cas : [traçabilité](../09-audit-2026-11/TRACEABILITY.md) et section 8 des [modes de défaillance](../09-audit-2026-11/FAILURE_MODES.md). Une saison calculée avec l'une ou l'autre définition ne se compare pas à l'autre avant recalcul.

| Mesure | Calcul |
| --- | --- |
| Temps en tête / à égalité / mené | somme des durées entre buts selon l'écart au score ; fin du match = `max(93, dernière minute de but + 1)`, 120 au moins après une prolongation ; affiché en % du total |
| Ouvre le score | matchs où le premier but est pour le club : V / N / D et points par match |
| Encaisse le premier | idem quand le premier but est adverse |
| Points pris après avoir été mené | somme des points des matchs où le club a été mené à un moment et a pris au moins 1 point |
| Points perdus après avoir mené | somme de `3 − points` des matchs où le club a mené à un moment sans gagner |

| 1re et 2e mi-temps | buts marqués et encaissés dans chaque mi-temps, et leur différence ; la mi-temps est celle que donne la source pour le tir, sinon la minute quand elle suffit (avant la 45e ou avec du temps additionnel, puis de la 61e à la 90e) ; un but en prolongation n'appartient à aucune des deux. Sans période de la source, un but de la 45e à la 60e peut être de l'une ou de l'autre, un but après la 90e du temps additionnel ou de la prolongation : son match sort des mi-temps (`halfMatches` compte ceux qui restent, et la note le dit quand ils sont moins nombreux) |
| Points à la pause | 3, 1 ou 0 point par match selon le score à la mi-temps, à côté des points réellement pris sur ces matchs |

Un club dont la différence chute en seconde période, ou qui prend moins de points à la fin qu'à la pause, finit moins bien qu'il ne commence ; l'inverse dit un club qui finit fort.

Exemple : mené 0-1 puis vainqueur 2-1 → 3 points « pris après avoir été mené ». Mené 1-0 puis 1-1 → 2 points « perdus après avoir mené ».

## Après les changements

Sous les états de match, la carte « Après les changements » lit `/api/teams/{id}/substitutions` (vues `api.team_change_matches` et `api.team_substitute_matches`), toutes compétitions de la saison :

- pour chaque match terminé du club où la source a noté un remplacement, le **score au premier remplacement du club** : le nombre d'événements de but qui le précèdent, comptés pour l'équipe à qui la source attribue le but (le score que la source écrit sur un but est celui d'avant le but dans certains matchs, d'après dans d'autres : il n'est pas lu) ;
- **points au premier changement** : 3, 1 ou 0 selon ce score, additionnés ; **points à la fin** : ceux réellement pris sur ces matchs ; la différence est ce qui a été gagné ou perdu ensuite ;
- les mêmes comptes selon que le club **menait**, était à **égalité** ou était **mené** à ce moment ;
- la minute moyenne du premier changement ;
- les **remplaçants décisifs** : les trois joueurs entrés en jeu (non titulaires de la composition, avec des minutes) qui comptent le plus de buts et de passes décisives sur ces entrées.

Un match n'est retenu que si les événements de but de chaque équipe donnent son score final (98,9 % des matchs de la saison 2026/2027 qui ont des événements). La carte dit ce qui a suivi les changements, pas ce qu'ils ont causé : un score évolue aussi sans eux.

## Buts par tranche de 15 minutes

Calculé dans `clubSummary` ([club-analysis.js](../../../dashboard/frontend/src/services/club-analysis.js#L157)), sans sortir de la mi-temps du but (`quarterOf`) :

$$
\text{tranche} = \min\!\left(5,\; \max\!\left(0,\; \left\lfloor \frac{\text{minute} - 0{,}01}{15} \right\rfloor\right)\right)
$$

Tranches : 0–15′, 16–30′, 31–45′, 46–60′, 61–75′, 76–90′+. La minute ajoutée n'est pas utilisée : un but à 45+2 tombe dans 31–45′, un but à 90+4 dans 76–90′+. Les contre son camp sont exclus.

## Dynamique des xG

`XgTrend` ([ClubScoutUI.jsx](../../../dashboard/frontend/src/components/ClubScoutUI.jsx)) place chaque match où les deux xG sont connus à sa date, toutes compétitions, et trace les moyennes des xG créés et concédés sur les 5 derniers matchs.

Depuis le 22 novembre 2026, les moyennes partent du premier match de la saison :
- **Saison précédente lue** (`usePreviousSeasonRows`, [club-scout.js](../../../dashboard/frontend/src/services/club-scout.js), une lecture `detail=summary` de plus) : la fenêtre des 4 premiers matchs est complétée par les derniers matchs de la saison d'avant, toutes compétitions, joués avant le premier match de la saison et avec leurs deux xG. Pour un promu, ce sont donc des matchs de la division inférieure.
- **Pas de saison précédente** (absente de la publication, aucun match du club ou lecture en échec) : la moyenne est partielle, sur 1, 2, 3 puis 4 matchs.
- **Affichage :** jusqu'au premier match dont les 5 matchs de la fenêtre sont tous de la saison, la courbe est en pointillés et la bande plus pâle. La légende l'indique (« Avec la fin de 25/26 » ou « Moins de 5 matchs ») et la carte de survol le précise (« Moyenne 5 matchs · dont 3 de 2025/2026 », « Moyenne sur 2 matchs »). Pendant la lecture de la saison précédente, la courbe commence au 5e match, comme avant.

## Tirs par situation

`shotProfile` ([club-scout.js](../../../dashboard/frontend/src/services/club-scout.js)) répartit tirs, xG et buts, pour et contre, entre six catégories. Une seule lecture des situations sert aussi au comptage des penalties ; elle reconnaît les codes normalisés des fiches de match intégrées et la graphie du fournisseur (17 novembre 2026) :

| Situation (code normalisé / fournisseur) | Catégorie |
| --- | --- |
| `regular_play` / `RegularPlay`, `individual_play` / `IndividualPlay` | Jeu placé |
| `fast_break` / `FastBreak` | Contre-attaque |
| `from_corner` / `FromCorner` | Corner |
| `set_piece` / `SetPiece`, `throw_in_set_piece` / `ThrowInSetPiece` | Autre CPA |
| `free_kick` / `FreeKick` | Coup franc direct |
| `penalty` / `Penalty` | Penalty |

Auparavant, seule la graphie du fournisseur était lue : un code normalisé, un penalty compris, tombait dans « Jeu placé », comme `ThrowInSetPiece` et toute situation inconnue.

- **Couverture.** Le tableau et la carte indiquent combien de matchs terminés disposent de tirs si la série est incomplète. Une liste vide ne vaut zéro que si la source confirme la couverture du match.
- **Situation inconnue ou absente.** Le tableau regroupe ces tirs sur la ligne « — » (`unclassified`, pour et contre).
- **Carte.** Le total comprend aussi les tirs sans coordonnées et ceux au-delà de 40 m de la ligne de but. Dans ce cas, la carte précise combien de tirs elle montre. La distance moyenne porte sur tous les tirs localisés. Un carré indique une issue inconnue.
- **Équipe :** un tir est du club ou de son adversaire selon les deux équipes réelles du match ; un tir d'une autre équipe, ou sans équipe, n'est d'aucun côté.
- **Séance de tirs au but :** ses tirs (`period` « penalties » ou « Penalties ») ne sont ni dans les catégories ni sur la carte ; un penalty du match reste dans « Penalty » (17 novembre 2026, étape 5).
- **xG :** le xG d'une catégorie est la somme des xG connus, inconnu (« — ») dès qu'un de ses tirs n'en a pas ; un xG nul connu reste 0, sur le tableau comme sur la carte. Sur la carte, un xG **absent** reste absent depuis le 17 novembre 2026 (VI-22) : son point est dessiné petit, « xG indisponible », et l'en-tête de la carte (`ShotPair`) rend un total inconnu.

Contre son camp exclus. Sur la carte des tirs du club, l'abscisse est retournée (`105 − x`) pour que le club attaque toujours du même côté. La carte « Coups de pied arrêtés » additionne corner + autre CPA + coup franc direct (penalties exclus). Cette addition (`setXg`, et la phrase « Contre-attaques et CPA réunis ») est inconnue dès qu'une catégorie l'est, et un 0 observé reste 0 (`sumKnown`, VI-22).

## Effectif

`clubSquad` ([club-analysis.js](../../../dashboard/frontend/src/services/club-analysis.js#L283)) et `SquadTable` ([ClubScoutUI.jsx](../../../dashboard/frontend/src/components/ClubScoutUI.jsx#L1957)) :

| Mesure | Calcul |
| --- | --- |
| Profil de chaque joueur | agrégation saison sur les matchs terminés du club (voir [Agrégation](../05-joueurs/01-agregation-saison.md)) |
| Part du temps de jeu | `100 × minutes du joueur / minutes possibles du club`, toutes compétitions. Chaque match terminé compte pour 90 minutes, ou 120 si la source signale une prolongation ou si un joueur a disputé plus de 90 minutes et au plus 120. |
| Buts, passes décisives, xG + xA | Chaque total exige une valeur pour chaque match joué. Les contributions directes exigent les buts et les passes décisives, le total xG + xA exige les deux mesures. |
| Joueurs utilisés | joueurs avec au moins un match joué |
| Continuité | nombre moyen de titulaires conservés d'un match au suivant, sur les matchs consécutifs dont les **11 titulaires** sont connus |
| Part des 11 plus utilisés | `100 × minutes des 11 joueurs les plus utilisés / minutes totales de l'effectif` |

## Bilan par système

`formationRecords` : V / N / D et buts pour / contre par système de jeu (4-3-3, 4-2-3-1…), sur les seuls matchs dont la formation est fournie.
