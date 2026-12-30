# Contrôle du dimanche et publication des fiches

Le collecteur permanent lance et surveille le contrôle du dimanche dans sa tâche existante. Il utilise sa propre connexion et partage le débit de PitchAPI avec les autres lectures de football. La collecte PannaData reste quotidienne. Le service de rattrapage ponctuel reste indépendant.

Le paramètre `--weekly-from 2021` de la tâche permanente correspond aux [droits du compte antérieur aux offres payantes](https://pitchapi.dev/pricing). Le premier millésime est celui de la saison chez le fournisseur, avant tout rattachement aux saisons sportives du site. Les éditions antérieures sont écartées à chaque inventaire et avant la reprise de chaque lecture. Une édition déjà enregistrée puis écartée reste visible dans le bilan avec la mention `OUTSIDE_PLAN`. Les éditions à venir sont découvertes automatiquement.

## Vérifier la mise en service

Le schéma de collecte et la version du lecteur doivent être compatibles. Le contrôle des tables se fait sur PostgreSQL 18 jetable. Depuis la racine du dépôt, ces commandes exercent le parcours avec un fournisseur simulé, y compris les refus et les reprises.

```sh
python3 backend/ci/db_guardrails.py
python3 backend/ci/run_suites.py test_weekly_collection test_panna_incremental_sync_e2e test_panna_native_sync_e2e test_opta_pass_links
python3 backend/ci/run_suites.py backend/api/test/match-families.test.mjs backend/api/test/matches.test.mjs backend/api/test/match-pages.test.mjs backend/api/test/players.test.mjs
node --test tests/match-analyses-late.test.mjs tests/match-pass-network.test.mjs tests/match-dates-zone.test.mjs
```

Le raccourci de lecture `PYTHONPATH=backend python3 -m vega.weekly --report` lit le dernier cycle dans la base fournie au processus. Une réponse nulle signifie qu’aucun cycle n’a encore été ouvert. Le rapport n’appelle aucun fournisseur.

Dans le journal de la tâche permanente, vérifier le démarrage de `weekly` puis l’événement `weekly_collection` avec la saison de départ et l’horaire de Paris. Avant le premier dimanche, le cycle vaut `null`. Ensuite, le journal indique le dimanche, l’état de clôture, le problème éventuel et l’heure de reprise. Le superviseur redémarre le processus après une interruption. Pour désactiver le traitement, retirer `--weekly-from` et sa valeur de la commande de la tâche permanente puis redéployer le collecteur. L’avancement reste en base.

Le processus `vega.weekly` sans option exécute des **écritures** et consomme le quota de la clé qui lui est confiée. Ne pas en démarrer une deuxième copie. L’option `--limit` borne les appels d’un essai, sans annuler ses écritures. Vérifier les droits des saisons, la fin de toute reprise historique et la capacité disponible avant une activation. Un refus d’accès doit être examiné avec le propriétaire de l’offre. Il ne vaut jamais permission de réessayer.

## Calendrier et reprise

Le premier cycle commence un dimanche à partir de 7 h 15 à Paris. Les dimanches suivants restent sur l’heure locale. Une interruption conserve le dernier cycle ouvert. En cas de longue interruption après une clôture, le traitement rattrape le dimanche écoulé le plus récent. La présence de travaux historiques ou de tâches urgentes, ainsi que l’import quotidien, suspend la progression entre les lectures.

Les saisons retenues suivent le catalogue authentifié et les exclusions du produit. Le contrôle enregistre les calendriers avant de demander les détails, vérifie le jour, les clubs, le score, les tirs au but et la clé active, puis relit les ajouts et les lacunes avant les autres matchs terminés. Les affiches retirées et les identités ambiguës restent consultables pour examen. Le dernier inventaire peut ajouter des éditions au cycle ouvert.

La progression de chaque rubrique est enregistrée avec les données acceptées. Un arrêt après la réponse et avant cette validation peut entraîner une nouvelle lecture. Une limitation du fournisseur conserve sa date de reprise. Un refus d’accès bloque le cycle et conserve le motif. Arrêter normalement le processus conserve la position en base.

## Lire les résultats

- Comparer les calendriers annoncés et contrôlés. Inspecter le retard, les retraits, les doublons, les conflits et les identités suspendues par édition. Une clôture administrative ne signifie pas que les données sont complètes.
- Comparer les rubriques attendues, reçues, modifiées, conservées, vides et explicitement indisponibles. Les erreurs et les demandes restant à examiner sont séparées des réponses vides. Les historiques entre deux clubs n’entrent pas dans la mention sous le score.
- Vérifier les valeurs physiques par équipe et par période. Une colonne manquante conserve sa dernière mesure fiable. Les mesures incompatibles restent séparées par source. Une liste d’événements ne se concatène jamais avec celle de l’autre fournisseur.
- Le premier passage quotidien indexe aussi les anciens fichiers d’actions déjà lus. Les passages suivants réexaminent les rencontres modifiées, les liens déplacés et les joueurs en attente. Un joueur retenu par un conflit d’identité reste sans attribution. Sur une rencontre partagée, une livraison qui ferait disparaître des buts confirmés conserve la liste publiée.
- Les tracés utilisent les seules actions localisées de PannaData. Un tir au but ne fait pas partie des passes des périodes jouées. Les liens du match entier sont estimés à partir de la prochaine action admissible, en six secondes et dix mètres au plus. Les liens des titulaires gardent leur fenêtre propre.
- Contrôler après publication un ancien lien, une nouvelle fiche, les deux clubs, un joueur et les totaux de saison. Comparer les fiches publiques et les contenus accessibles avec les droits habituels. Les contrôles de rendu locaux peuvent simuler une couverture partielle sans ouvrir d’accès au contenu protégé.
