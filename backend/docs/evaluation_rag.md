# Évaluation du RAG

Catalogue officiel 2026-2027, en mémoire, **sans LLM**, questions en français.

## Résultat

Réponses correctes, telles que le candidat les reçoit :

| Jeu de questions | Avant | Après | Rôle |
|---|---|---|---|
| Réglage | 14/45 | 45/45 | Choix des paramètres |
| Contrôle | 6/21 | 21/21 | Mesuré une fois (18/21), puis consulté pour corriger |
| Validation | 4/23 | 23/23 | Mesuré une fois (12/23), puis consulté pour corriger |
| **Final** | **4/22** | **19/22** | Écrit avant les dernières corrections, mesuré une seule fois |

**Le chiffre à retenir est 19/22.** Les autres jeux ont servi à améliorer la recherche : leurs 100 % ne prouvent rien sur des questions nouvelles. Avec 22 questions, l'incertitude reste large.

Passage attendu retrouvé parmi les 3 premiers (jeu final) : 3/17 avant, 15/17 après. Les 5 questions finales sans réponse sont toutes reconnues comme telles.

Une réponse est correcte si elle contient les faits attendus et cite la bonne formation. Pour une question sans réponse, l'agent doit dire qu'il n'a pas de réponse précise. Cinq bonnes réponses sont données « avec réserve » : l'information est là, précédée de « je n'ai pas trouvé de réponse précise » (VAL-FORM-05, VAL-TARI-01, FIN-FORM-01, FIN-ADMI-03, FIN-TARI-02).

## Échecs restants

| Question | Ce qui se passe |
|---|---|
| Je voudrais savoir ce qu'on apprend en deuxième année de licence en gestion | Pas reconnue comme une question : l'agent interroge le candidat sur ses goûts |
| Où mène la licence en mécatronique ? | « mène » n'est pas relié aux débouchés |
| Les maths sont-elles importantes pour être pris en Business Intelligence ? | « maths » n'est pas relié à « mathématiques » |

Ils sont laissés tels quels pour que la mesure finale reste honnête. La cause est commune : la recherche compare des mots. Le remède durable est une recherche par embeddings en complément, à mesurer avec ce même script.

## Questions de test

`evaluation/questions_rag.json` : 111 questions, dont 25 sans réponse.

| Formations | Prérequis | Admissions | Tarifs | Sans réponse |
|---|---|---|---|---|
| 26 | 20 | 20 | 20 | 25 |

Chaque question indique l'établissement, la formation, le type de passage et le texte attendus. Pour les questions sans réponse, la raison est notée (par exemple : l'ISB ne publie aucun tarif).

## Ce qui a changé

1. **Découpage.** Avant, seule la description de chaque formation était cherchée. Maintenant 192 passages couvrent aussi spécialités, débouchés, matières, conditions, frais et paiement. Ils sont construits à partir de la base à chaque question : un tarif archivé disparaît aussitôt.
2. **Recherche.** BM25 sur des mots normalisés, après reconnaissance de la formation et du sujet.
3. **Savoir dire non.** Si la question n'est pas couverte, l'agent le dit ; si la formation est connue, il montre les passages proches avec cette réserve.

## Choix des paramètres (jeu de réglage)

| Taille max. | k | Passage trouvé | Rang moyen inverse | Mots lus | Sans réponse rejetées |
|---|---|---|---|---|---|
| 30 mots | 3 | 33/35 | 0,82 | 59 | 9/10 |
| 50 mots | 3 | 33/35 | 0,83 | 103 | 9/10 |
| 80 mots | 1 | 28/35 | 0,80 | 42 | 10/10 |
| **80 mots** | **3** | **35/35** | **0,89** | **124** | **10/10** |
| 80 mots | 5 | 35/35 | 0,89 | 205 | 9/10 |
| 120 mots | 3 | 35/35 | 0,89 | 147 | 10/10 |
| 200 mots | 3 | 35/35 | 0,93 | 163 | 10/10 |

80 mots et 3 passages suffisent à tout retrouver avec le moins de texte. La reprise de 15 mots entre passages n'apporte rien. 200 mots classe un peu mieux mais allonge les réponses : à reconsidérer si le LLM les rédige. Le seuil de couverture est fixé à 0,6 (dès 0,5, les 10 questions sans réponse sont rejetées).

Réglages : `RAG_CHUNK_WORDS`, `RAG_CHUNK_OVERLAP`, `RAG_TOP_K`, `RAG_MIN_COVERAGE`.

## Non mesuré

- **Avec le LLM** : le modèle n'a pas été appelé pendant cette mesure. Son choix d'outil et la rédaction des réponses sont testés avec de fausses réponses, pas sur le vrai modèle. `RAG_LLM_ANSWER` reste donc désactivé.
- **Dérija et Arabizi** : le jeu est en français.
- **Vraies questions de candidats** : celles-ci ont été rédigées pour le test.

## Relancer

Depuis `backend`, avec l'environnement Python du projet (aucune base nécessaire) :

```bash
python -m evaluation.evaluer_rag                        # tous les jeux
python -m evaluation.evaluer_rag --reglage              # compare découpages, k et seuils
python -m evaluation.evaluer_rag --llm                  # avec le LLM configuré dans .env
python -m evaluation.evaluer_rag --rapport detail.json  # réponses question par question
```

### Avec Docker

Depuis la racine du projet, sous PowerShell, une fois l'image du backend construite :

```powershell
docker run --rm -e PYTHONDONTWRITEBYTECODE=1 -v "${PWD}/backend:/srv:ro" smartcampus-backend python -m evaluation.evaluer_rag
docker run --rm -e PYTHONDONTWRITEBYTECODE=1 -v "${PWD}/backend:/srv:ro" smartcampus-backend sh -c "pip install -q -r requirements-dev.txt && python -m pytest -q -p no:cacheprovider"
```
