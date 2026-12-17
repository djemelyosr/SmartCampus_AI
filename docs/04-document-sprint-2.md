# Document de sprint 2 — Services et IA

## 1. Objectif du sprint

Le sprint 2 transforme les fondations du sprint 1 en services intelligents :
gestion documentaire, recherche RAG, orchestration de l’agent et parcours
candidat.

## 2. Répartition par membre

| Membre | Responsabilité | Tâches attribuées |
|---|---|---|
| Membre 1 — SS | Gestion documentaire et API des documents | SA-39, SA-40, SA-41, SA-42, SA-44, SA-47, SA-48, SA-53 |
| Membre 2 — NK | Préparation des données et alimentation vectorielle | SA-43, SA-45, SA-46, SA-49, SA-50 |
| Membre 3 — AO | Intégration LLM, outils et réponses avec sources | SA-54, SA-55, SA-60, SA-62, SA-63 |
| Membre 4 — FK | Recherche RAG, évaluation et orientation agentique | SA-51, SA-52, SA-56, SA-57, SA-58, SA-59, SA-61, SA-64, SA-65, SA-66, SA-67 |
| Membre 5 — YD | Parcours candidat, équivalence, préinscription et entretien | SA-68, SA-69, SA-70, SA-71, SA-72, SA-73, SA-74, SA-75, SA-76, SA-77, SA-78, SA-79, SA-80 |

## 3. Epic SA-39 — Gestion documentaire et alimentation de la base de connaissances

- **SA-39** : pilotage de l’epic — membre 1.
- **SA-40 à SA-42** : publication des documents, API et métadonnées — membre 1.
- **SA-43** : préparation des documents pour le RAG — membre 2.
- **SA-44** : extraction du texte — membre 1.
- **SA-45 et SA-46** : découpage, embeddings et base vectorielle — membre 2.
- **SA-47** : synchronisation PostgreSQL/base vectorielle — membres 1 et 2.
- **SA-48** : détection des changements — membre 1.
- **SA-49 et SA-50** : indexation, modifications, suppressions et erreurs — membre 2.

## 4. Epic SA-51 — Recherche documentaire RAG et fiabilité des réponses

- **SA-51 et SA-52** : architecture de recherche et réponses à partir des sources — membre 4.
- **SA-53** : recherche dans la base vectorielle — membre 1.
- **SA-54 et SA-55** : transmission des passages au LLM et API avec sources — membre 3.
- **SA-56 à SA-58** : questions de test, évaluation et amélioration du RAG — membre 4.

## 5. Epic SA-59 — Orchestration de l’agent et orientation académique

- **SA-59** : pilotage de l’epic — membre 4.
- **SA-60 et SA-61** : architecture agentique et orchestration — membres 3 et 4.
- **SA-62 et SA-63** : sélection des outils et sécurisation des actions — membre 3.
- **SA-64 à SA-67** : orientation personnalisée et consultation des formations — membre 4.

## 6. Epic SA-68 — Services de préinscription, d’équivalence et d’entretien

- **SA-68 et SA-69** : services et dossier d’équivalence — membre 5.
- **SA-70 à SA-72** : comparaison des matières, rapport et décision humaine — membre 5.
- **SA-73 à SA-76** : préinscription, rendez-vous et accompagnement par l’agent — membre 5.
- **SA-77 à SA-80** : banque de questions, entretien interactif et rapport de compétences — membre 5.

## 7. Ordre d’exécution et dépendances

1. Le membre 1 publie les documents et fournit les métadonnées.
2. Le membre 2 extrait, découpe et indexe les contenus dans la base vectorielle.
3. Le membre 4 valide la recherche RAG et sa fiabilité.
4. Le membre 3 connecte les passages retrouvés au LLM et sécurise les outils.
5. Le membre 5 intègre l’orientation, la préinscription, les rendez-vous et l’entretien.

Les tests d’intégration vérifient le flux complet :

```text
Document officiel → extraction → embeddings → recherche RAG
→ réponse LLM avec sources → orientation ou service candidat
```

## 8. Critères de réussite

- Les documents officiels sont enregistrés avec leurs métadonnées.
- La base vectorielle est alimentée et synchronisée avec PostgreSQL.
- Les réponses RAG citent les passages utilisés.
- L’agent ne peut exécuter que les outils autorisés.
- Les parcours d’orientation, de préinscription et d’entretien sont testés.
- Les décisions d’admission et d’équivalence restent validées par un humain.

## 9. Implémentation SA-40 / SA-41

Les documents officiels sont rattachés à leur établissement et doivent
provenir des référentiels IIT ou ISB :

- [Site officiel IIT](https://iit.tn/)
- [Site officiel ISB](https://isb.tn/)

Les API backend disponibles sont :

| Méthode | Endpoint | Fonction |
|---|---|---|
| `POST` | `/api/v1/documents` | Importer un document et ses métadonnées |
| `GET` | `/api/v1/documents` | Consulter les documents publiés ou les brouillons autorisés |
| `GET` | `/api/v1/documents/{id}` | Consulter un document |
| `PATCH` | `/api/v1/documents/{id}` | Modifier le titre ou la source et revenir en brouillon |
| `POST` | `/api/v1/documents/{id}/publish` | Publier la version courante |
| `DELETE` | `/api/v1/documents/{id}` | Retirer un document de la base publique |

Les opérations d’écriture sont réservées à l’administrateur et au responsable
académique de l’établissement concerné. Chaque import calcule un checksum
SHA-256, conserve le type MIME, le nom original, la version et l’utilisateur
responsable. Un document retiré ou en brouillon n’est jamais visible par un
visiteur public ni transmis au système RAG.

## 10. Collecte des sources officielles et diversité linguistique

Comme aucun fichier initial n'est disponible, la collecte commence par les pages publiques des deux établissements : [IIT](https://iit.tn/) et [ISB](https://isb.tn/). Le script [`collect_official_sources.py`](../backend/scripts/collect_official_sources.py) parcourt uniquement ces domaines, suit leurs liens internes, conserve le texte HTML et les PDF trouvés, puis écrit un corpus avec l'URL, l'établissement, le titre, la date de collecte et le checksum SHA-256. Une erreur d'accès à un site est enregistrée dans `errors` sans interrompre la collecte de l'autre source.

Depuis le dossier `backend`, exécuter :

```powershell
python scripts/collect_official_sources.py --output ..\docs\official-corpus.json --max-pages 40
```

Les variantes tunisiennes et Arabizi sont ensuite générées par [`synthesize_tunisian_variants.py`](../backend/scripts/synthesize_tunisian_variants.py) :

```powershell
python scripts/synthesize_tunisian_variants.py ..\docs\official-corpus.json --output ..\docs\official-tunisian-arabizi.json
```

Ces variantes sont des formulations de questions, pas de nouvelles données institutionnelles. Chaque entrée garde `source_url`, `source_document_id`, la langue (`fr`, `ar-TN` ou `arabizi`) et `review_status=pending_human_review`. Elles doivent être relues par un membre tunisophone avant l'indexation RAG. Les faits, tarifs, conditions et programmes restent toujours ceux du contenu officiel lié ; la synthèse linguistique ne doit jamais en créer de nouveaux.

### Fichiers prêts pour Swagger

Pour obtenir des fichiers sélectionnables dans le champ `file` de
`POST /api/v1/documents`, exporter le corpus collecté :

```powershell
python scripts/export_official_documents.py ..\docs\official-corpus.json `
  --output-dir ..\docs\official-upload-files --format both
```

Le dossier `docs/official-upload-files` contient des fichiers `.txt`, `.html`,
`.docx` et `.pdf` pour chaque page possédant du texte. Chaque fichier inclut le titre,
l'établissement et l'URL officielle. Dans Swagger, sélectionner par exemple
`iit-...txt`, choisir `IIT`, reprendre son titre et utiliser son URL IIT comme
`source_uri`. Ces fichiers sont des exports locaux du contenu public collecté;
ils ne remplacent pas la vérification de la source avant publication.

## 11. SA-42 – Enregistrer les fichiers et leurs informations

Chaque import est maintenant enregistré avec :

- `storage_key` : lien vers le fichier réellement stocké dans `SMARTCAMPUS_DOCUMENT_STORAGE_DIR` ;
- `original_filename`, `content_type` et `checksum_sha256` ;
- `title` et `category` ;
- `program_id` lorsque le document concerne une formation ;
- `version` et `status` (`draft`, `published`, `withdrawn`).

La formation associée doit exister dans PostgreSQL et appartenir au même établissement que le document. La migration `6d2c4e8a1f90_add_document_metadata` ajoute `category` et la clé étrangère `program_id` à `document_sources`.

Exemple Swagger pour `POST /api/v1/documents` :

```text
institution = IIT
category = programme
title = Licence Big Data et Analyse de Données
program_id = <UUID de la formation IIT>
source_uri = https://iit.tn/big-data-et-analyse-de-donnees/
file = fichier PDF, DOCX, HTML ou TXT
```

Le document reste en brouillon après l'import. La publication via
`POST /api/v1/documents/{id}/publish` rend l'enregistrement visible au public.

## 12. Associer un document à une formation et vérifier le stockage

`program_id` est l'identifiant UUID de la ligne `programs` correspondant à la formation. Il ne faut pas saisir le nom de la formation dans ce champ.

Pour retrouver l'UUID dans Swagger :

1. Ouvrir `GET /api/v1/programs?institution=IIT` et cliquer sur **Execute**.
2. Rechercher `Licence Big Data et Analyse de Données` dans la réponse.
3. Copier la valeur `id` de cet objet.

Si la formation n'existe pas encore, la créer avec `POST /api/v1/programs`, puis réutiliser la valeur `id` retournée. Le niveau correspondant à une licence est `bachelor`.

Pour associer un document déjà importé, s'authentifier dans Swagger puis appeler `PATCH /api/v1/documents/{document_id}` avec :

```json
{
  "category": "programme",
  "program_id": "<UUID de la formation IIT>"
}
```

L'API vérifie que la formation existe et qu'elle appartient à IIT. Une valeur `null` reste valide pour un document général, mais le document n'est alors relié à aucune formation.

Avec Docker, les métadonnées sont stockées dans PostgreSQL (`programs` et `document_sources`). Le fichier binaire est stocké dans `backend/storage/documents`; le volume déclaré dans `compose.yaml` le conserve après le redémarrage ou la recréation du conteneur API.

Pour appliquer les migrations et consulter les données :

```powershell
docker compose up -d --build
docker compose exec api python -m alembic upgrade head
docker compose exec db psql -U smartcampus -d smartcampus
```

Puis exécuter par exemple :

```sql
SELECT d.id, d.title, d.category, d.program_id, d.version, d.status,
       p.name AS formation, d.storage_key
FROM document_sources d
LEFT JOIN programs p ON p.id = d.program_id
ORDER BY d.created_at DESC;
```

Les enregistrements peuvent aussi être visualisés dans Swagger à `http://localhost:8000/docs`. Pour une vue graphique, connecter pgAdmin ou DBeaver à `localhost:5432`, base `smartcampus`, utilisateur `smartcampus` et le mot de passe défini dans `.env` (par défaut `smartcampus_dev_only`).

## 13. SA-44 – Extraire le texte des documents

Le service d'extraction est disponible pour les responsables authentifiés :

- `POST /api/v1/documents/{document_id}/extract` lit le fichier PDF, DOCX, HTML ou TXT et enregistre le résultat ;
- `GET /api/v1/documents/{document_id}/extraction` restitue le texte extrait, le nombre de caractères, le nombre de pages et les avertissements ;
- le statut `succeeded` signifie que l'extraction est complète, `incomplete` indique qu'une ou plusieurs pages sont vides, et `failed` indique qu'aucun texte exploitable n'a été trouvé ou que le fichier est illisible.

Pour un PDF, l'extraction est effectuée page par page. Pour un DOCX, les paragraphes et les tableaux sont lus et les styles `Heading` sont conservés afin de préserver les sections. Le texte enregistré sera réutilisé par SA-45 pour le découpage en passages et la génération des embeddings.

## 14. SA-45 – Découper les textes et générer les embeddings

Après `POST /api/v1/documents/{id}/extract`, le responsable peut lancer :

```text
POST /api/v1/documents/{id}/chunks?max_chars=1200&overlap=160
```

Le service découpe le texte sur les paragraphes et les fins de phrase, conserve les titres et ajoute un chevauchement composé de phrases complètes entre deux passages pour éviter de perdre le contexte ou de commencer un passage au milieu d'une phrase. Chaque passage est enregistré dans `document_chunks` avec son index, son embedding, le modèle utilisé et les métadonnées `institution`, `title`, `category`, `program_id`, `source_uri`, `version`, `section` et positions dans le texte. `max_chars` doit être au moins égal à 200; `overlap` est exprimé en caractères et doit rester inférieur à `max_chars`.

Le modèle par défaut est `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`, adapté aux textes français et multilingues. Les embeddings sont normalisés et stockés avec leur nom de modèle afin de garantir la compatibilité des futures recherches. Le modèle est chargé à la première exécution ; le conteneur doit donc pouvoir télécharger le modèle Hugging Face ou disposer d'un cache préalablement monté.

Pour vérifier les passages :

```text
GET /api/v1/documents/{id}/chunks
```

La génération remplace les anciens passages du même document, ce qui permet de relancer le traitement après une nouvelle version ou après avoir changé la taille des chunks.

En PostgreSQL, la colonne `document_chunks.embedding` utilise `pgvector(384)` pour permettre les recherches vectorielles. En environnement SQLite de test, elle est représentée en JSON pour conserver la compatibilité des tests ; le backend Docker utilise PostgreSQL et le type vectoriel.

## 15. Corrections SA-45 : encodage et paragraphes longs

Le pipeline normalise maintenant les séquences d'encodage corrompues comme `Ã‰tablissement`, `PrÃ©-Inscription` ou `â€™` avant le découpage. Les paragraphes dépassant `max_chars` sont découpés d'abord par phrases, puis par mots si une phrase reste trop longue. Chaque chunk respecte donc la limite demandée, avec le chevauchement configuré.

Pour corriger des chunks déjà générés, relancer les deux traitements dans Swagger :

```text
POST /api/v1/documents/{id}/extract
POST /api/v1/documents/{id}/chunks?max_chars=1200&overlap=160
```

## 16. Collecte complète et nettoyage des sources IIT/ISB

Le collecteur parcourt les liens internes de `https://iit.tn/` et `https://isb.tn/`, dans la limite configurable de `--max-pages` (200 par défaut). Les liens PDF sont également téléchargés et leur texte est extrait lorsque le PDF contient une couche texte.

Les zones globales répétitives sont ignorées pendant l'extraction HTML : `header`, `nav`, `footer`, `aside`, formulaires, scripts, cookies, menus, fils d'Ariane et réseaux sociaux. Les liens présents dans ces zones restent parcourus afin de ne pas perdre des pages officielles. Les titres, paragraphes, listes et sections du contenu principal sont conservés, puis les lignes identiques sont dédupliquées.

Pour reconstruire le corpus officiel :

```powershell
python scripts/collect_official_sources.py --output ..\docs\official-corpus.json --max-pages 200 --delay 0.25
python scripts/export_official_documents.py ..\docs\official-corpus.json --output-dir ..\docs\official-upload-files --format both
```

Chaque document doit être relu avant publication. Le champ `source_url` conserve la provenance officielle et `review_status` signale les PDF sans texte ou les documents nécessitant une vérification humaine.

## SA-46 — Créer et alimenter la base de données vectorielle

La table `document_chunks` stocke chaque passage, son modèle d'embedding, ses métadonnées et son vecteur `pgvector(384)`. La migration initiale active l'extension PostgreSQL `vector`; la migration `8c9d0e1f2345` ajoute la colonne d'embedding et son modèle.

Le service expose `GET /api/v1/documents/search?query=...&institution=IIT&limit=5&min_score=0.35`. La recherche encode la question avec le même modèle multilingue que les passages, puis utilise la distance cosinus pgvector. `min_score` est un seuil de pertinence compris entre 0 et 1 (0,35 par défaut); augmenter cette valeur élimine les passages moins proches, tandis que la diminuer élargit les résultats. Elle joint `document_sources` et impose `status = published`. Un compte académique est automatiquement limité à son établissement; un document `draft`, `withdrawn` ou `failed` n'est jamais renvoyé.

Après le démarrage Docker et les migrations :

```powershell
 docker compose exec api alembic upgrade head
 docker compose exec api python scripts/seed_vector_demo.py
```

Dans Swagger (`http://localhost:8000/docs`), exécuter `GET /api/v1/documents/search` avec `query=Licence Big Data`. Le résultat doit contenir le catalogue publié et ne doit pas contenir le brouillon. Pour créer les vecteurs d'un document importé, exécuter dans l'ordre `POST /api/v1/documents/{id}/extract`, puis `POST /api/v1/documents/{id}/chunks`, puis publier le document avec `POST /api/v1/documents/{id}/publish`.

## SA-47 — Synchroniser PostgreSQL et la base vectorielle

Les métadonnées du document, son extraction et ses passages vectorisés restent liés par `document_source_id`. La synchronisation s'appuie sur un journal d'événements PostgreSQL afin qu'un traitement ultérieur puisse prendre en charge les nouveaux documents et les documents modifiés ou retirés.

## SA-48 — Détecter les changements des documents

La table `document_change_events` enregistre automatiquement les actions `created`, `updated`, `published` et `withdrawn`, avec le statut précédent, le nouveau statut, la version, l'utilisateur responsable, la date et les détails de la modification. Les événements sont écrits dans la même transaction que la modification du document : un événement ne peut donc pas être créé sans la modification correspondante.

Pour vérifier le journal dans Swagger, ouvrir `http://localhost:8000/docs`, exécuter d'abord `POST /api/v1/documents` avec un compte académique, puis exécuter `POST /api/v1/documents/{document_id}/publish`, `PATCH /api/v1/documents/{document_id}` et `DELETE /api/v1/documents/{document_id}`. Enfin, exécuter `GET /api/v1/documents/{document_id}/changes`. La réponse doit afficher successivement les actions réalisées, par exemple `created`, `published`, `updated` et `withdrawn`.

Lorsqu'une version publiée est modifiée, son statut repasse à `draft` et un événement `updated` est enregistré. Lorsqu'une nouvelle version est publiée, l'ancienne version publiée portant le même titre est retirée et reçoit un événement `withdrawn`.

## SA-49 — Automatiser le traitement et l'indexation

Chaque événement crée un élément idempotent dans `document_sync_runs`. Sous PostgreSQL, une tâche d'arrière-plan traite automatiquement la file après la réponse HTTP : un document publié est extrait, découpé, vectorisé puis indexé dans `document_chunks`. Un document en brouillon ou retiré entraîne la suppression de ses passages vectoriels. Les états sont `queued`, `running`, `succeeded`, `failed` et `cancelled`.

Les routes `GET /api/v1/documents/{id}/sync-runs` et `POST /api/v1/documents/{id}/sync-runs/{run_id}/retry` permettent de suivre un traitement et de relancer un échec. La clé d'idempotence est liée à l'événement de changement; une relance supprime d'abord les anciens chunks avant de les recréer, ce qui évite les doublons.

## SA-50 — Gérer les modifications, suppressions et erreurs

Une modification d'un document publié repasse en brouillon et reconstruit son index lors de sa prochaine publication. Un retrait supprime les chunks associés tout en conservant le document et son historique. En cas d'erreur d'extraction, de fichier absent ou d'embedding indisponible, le traitement passe à `failed` avec un message; il peut être relancé depuis Swagger avec la route de retry.

## SA-51 - Recherche documentaire RAG et fiabilite des reponses

La recherche documentaire fournit au futur agent RAG un contexte provenant exclusivement des documents officiels publies. Elle constitue l'etape de verification avant l'appel au LLM : le modele ne doit recevoir que les passages retrouves et leurs metadonnees de provenance. La generation de la reponse avec citations sera completee par SA-54 et SA-55.

## SA-52 - Repondre aux candidats a partir des documents officiels

Pour une question de candidat, le backend utilise `GET /api/v1/documents/search` afin de preparer les passages de contexte. Chaque resultat contient le titre du document, l'institution, l'URL officielle, la categorie, la version, l'index du chunk et le score de similarite. Ces informations permettront d'afficher les sources dans la reponse finale et d'empecher une reponse non justifiee.

## SA-53 - Developper la recherche dans la base vectorielle

La route `GET /api/v1/documents/search` encode la question avec le meme modele multilingue `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` (384 dimensions), puis calcule la similarite cosinus dans pgvector. Le filtre `document_sources.status = published` est applique avant le classement ; les comptes academiques sont en plus limites a leur institution (IIT ou ISB). Le parametre `min_score` (0,35 par defaut) ecarte les passages trop eloignes.

Le service recupere jusqu'a trois fois le nombre demande de candidats (plafond 60), puis supprime les passages dont le contenu est identique apres normalisation des espaces et de la casse. Le score le plus eleve est conserve ; les passages `draft`, `withdrawn` ou appartenant a un autre etablissement ne sont jamais exposes. Cette deduplication evite de repeter une meme information dans le contexte du LLM.

Dans Swagger (`http://localhost:8000/docs`) :

```text
GET /api/v1/documents/search
query=admission en Licence Big Data a l'IIT de Sfax
institution=IIT
limit=5
min_score=0.35
```

La reponse `results` doit contenir uniquement les passages pertinents et publies, avec `document_id`, `document_title`, `source_uri`, `chunk_index`, `content` et `score`. Si aucun passage ne depasse le seuil, `results` est vide : l'agent devra alors signaler qu'il ne dispose pas d'une source officielle suffisante au lieu d'inventer une reponse.
