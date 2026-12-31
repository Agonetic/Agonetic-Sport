# Essais en parallèle hors public

Le dossier privé du candidat lie les poids à une comparaison finale. L’empreinte du dossier est transmise indépendamment. Les commandes suivantes utilisent le même dossier privé et le même identifiant de version à chaque étape. Le fichier de poids doit rester disponible et inchangé.

```bash
trial() {
  local action="$1"
  shift
  python3 -m backend.releases "$action" --store "$PRIVATE/desk" --release "$HANDOFF_SHA256" "$@"
}
trial stage --manifest "$PRIVATE/handoff.json" --artifact "$PRIVATE/weights"
trial pair --snapshot "$PRIVATE/new-batch.json" --sha256 "$NEW_SHA256" \
  --signature "$PRIVATE/new-batch.sig" --publisher "$PRIVATE/publisher.pem" \
  --predictions "$PRIVATE/shadow.json"
trial settle --results "$PRIVATE/outcomes.json"
trial status
```

Le calculateur candidat s’exécute dans son environnement de confiance sur les entrées du nouveau lot. Il produit `shadow.json`, avec `artifact_sha256` pour les poids utilisés, `target` pour l’empreinte des entrées et `rows` contenant `id`, `at` et `p`. Ces déclarations relient le résultat au calculateur. Le bureau ne charge aucun code reçu. La collecte des résultats intervient ensuite, dans un tableau indépendant de lignes `id`, `settled_at`, `y`. Le résultat doit être postérieur à la limite du match.

Un lot vérifié doit comporter suffisamment de nouveaux groupes et dépasser le gain minimal de log-loss fixé avant validation. Ce contrôle prospectif de dérive complète l’intervalle d’incertitude de l’examen final. Un changement de référence impose une nouvelle comparaison.

Après examen humain favorable, l’opérateur enregistre lui-même sa décision avec `trial approve --by "$OPERATOR"`. Le nom consigne la décision locale. Il n’accorde aucune permission de service. Répéter `pair` puis `settle` sur les lots suivants pour surveiller la dérive. La perte du gain minimal resélectionne la référence privée. `trial rollback` clôt l’essai sur cette référence.

Seul le circuit de publication existant du site peut autoriser et exposer une version publique. Le journal de suivi est indépendant du registre applicatif et ne remplace ni ses contrôles ni l’autorisation de déploiement.
