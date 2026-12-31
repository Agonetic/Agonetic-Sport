# Publier une preuve de prévision pour le Lab privé

Ces commandes hors ligne n’ouvrent aucune connexion au site. Les données restent en dehors de Git dans un répertoire privé. Exécuter depuis la racine de Vega-Sport avec Python 3.12 ou ultérieur et Node pour le calcul navigateur.

```bash
python3 -m backend.exports inventory
python3 -m backend.exports seal "$PRIVATE/capture.json" "$PRIVATE/batch.json"
python3 -m backend.exports verify "$PRIVATE/batch.json" --sha256 "$BATCH_SHA256"
```

Le premier exemple est un calcul fictif qui sert uniquement à contrôler les formats. Enregistrer le contenu dans `capture.json`.

```json
{
  "kind": "synthetic",
  "method": "forecast",
  "engine": "server",
  "parameters": {"home":[0.24,0.6],"away":[0.12,0.54],"rho":-0.07},
  "fit_groups": ["history"],
  "trained_until": 1,
  "rows": [{
    "id":"a1","group":"day1","as_of":3,"at":4,"cutoff":5,
    "inputs":{"elo_home":1590,"elo_away":1532,"neutral":false,"terms":[-0.05,0.85,1.07]}
  }]
}
```

Pour une prévision effectivement publiée, utiliser `published` et fournir aussi `p` et `displayed` sur chaque ligne. Les deux valeurs viennent de la capture d’origine. Un ajustement rétrospectif est un `refit`. Il conserve son propre identifiant. Utiliser un lot par moteur et par jeu de paramètres. Un changement de code, d’interpréteur, de paramètres ou d’historique change l’identité du calcul.

| Méthode | Entrées au moment de la décision |
| --- | --- |
| `forecast` sur serveur | Forces après correction, terrain neutre, termes figés du match dans l’ordre rho, échelle domicile, échelle extérieur. Donner `null` pour le calcul Elo seul |
| `inplay` sur serveur ou navigateur | `rates` après ajustements, `minute` de 0 à 97 et `state` avec buts domicile, buts extérieur, rouges domicile, rouges extérieur. Le modèle contient `version`, `profile`, `down`, `up` et les éventuels `ahead`, `behind`, `rho` |
| `xg` sur serveur | `coefficients` dans l’ordre officiel et `penalty` pour la probabilité sur penalty. Chaque tir indique `penalty` vrai ou faux. Hors penalty, fournir aussi `situation`, `body`, `distance`, `angle` dans les unités du moteur |

Pour une lecture des valeurs brutes stockées dans les colonnes PostgreSQL de type `real` d’avant-match ou de tir, ajouter `"storage": "real"` à la racine. Le rejeu quantifie alors le calcul en simple précision avant la comparaison exacte. Le mode par défaut `native` compare la sortie directe des moteurs.

Pour un match, les probabilités suivent l’ordre domicile, nul, extérieur. Pour un tir, fournir un scalaire. Le format contrôle la sortie du calcul puis les probabilités publiées à quatre décimales. Le direct couvre le temps réglementaire et les arrêts de jeu prévus par le moteur. Le rejeu commence aux entrées du moteur, après collecte et préparation des variables. Garder hors du lot les données d’après-match.

Utiliser des secondes UTC entières pour la dernière donnée d’entraînement, la dernière information autorisée, la publication et la limite de prévision, dans cet ordre. Chaque observation a un identifiant unique. Le groupe réunit les observations dépendantes. La signature est délivrée par le responsable de publication avec sa clé indépendante après rapprochement du lot et des observations réelles. Elle couvre les octets exacts du lot, au format de signature détachée OpenSSL SHA-256. Communiquer l’empreinte du lot par un canal indépendant. Le Lab conserve une publication sans signature au statut « à vérifier ».

L’inventaire contient aussi les autres méthodes qui ne disposent pas encore d’un adaptateur de rejeu. Sa présence n’atteste aucune publication. Les fichiers de code d’un autre dépôt, poids, clés et résultats ne sont jamais embarqués dans le lot.

Les [essais en parallèle](../releases/README.md) utilisent les mêmes captures.
