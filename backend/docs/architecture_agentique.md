# Architecture agentique de SmartCampus

## Décision

**Un agent unique et borné, avec un choix d'outil hybride : les règles d'abord, le LLM seulement quand elles ne reconnaissent pas la demande. Le backend exécute toujours.**

C'est le même principe que l'agent d'entretien (SA-79) : le modèle choisit, le code vérifie et exécute.

## Solutions comparées

| | A. Règles seules (avant) | **B. Agent unique borné, hybride (retenu)** | C. Agent ReAct libre | D. Multi-agents (LangGraph) |
|---|---|---|---|---|
| Principe | Mots-clés, puis réponse | Règles, sinon le LLM choisit 1 outil dans une liste fermée | Le LLM enchaîne les outils jusqu'à ce qu'il s'arrête | Un superviseur répartit entre agents spécialisés |
| Complexité | Faible | Moyenne : 3 modules, aucune dépendance ajoutée | Moyenne | Forte : graphe, états partagés, nouvelle dépendance |
| Coût par message | 0 appel LLM | 0 appel si la demande est claire, 1 sinon (2 avec `RAG_LLM_ANSWER`), hors reformulation en dérija | Plusieurs appels, nombre variable | Plusieurs appels par agent |
| Temps de réponse | Immédiat | Immédiat sur demande claire ; sinon 12 s au plus avant repli sur les règles | Variable, cumulé | Le plus long |
| LLM indisponible | Aucun effet | L'agent fonctionne, sans le choix par LLM | Agent arrêté | Agent arrêté |
| Formulations imprévues | Faible | Bonne avec le LLM, limitée sans lui | Bonne | Bonne |
| Contrôle et tests | Total | Total sur l'exécution ; choix du LLM vérifié | Difficile | Difficile |

**Pourquoi B.** Le LLM tourne derrière un tunnel (Colab, Kaggle, ngrok) et n'est pas toujours joignable : C et D rendraient le chat dépendant de lui. Le besoin compte six outils et une seule opération d'écriture, ce qui ne justifie pas plusieurs agents.

**Quand passer à D.** Si l'agent doit mener des tâches longues avec reprise (plusieurs jours, plusieurs validations), ou si le nombre d'outils dépasse ce qu'un seul choix peut départager. Les outils de `agent_tools.py` seraient réutilisables tels quels.

## Qui fait quoi

| Décision confiée à l'agent | Traitement réalisé par le backend | Validation humaine |
|---|---|---|
| Comprendre le besoin et choisir un outil | Retrouver les formations citées, vérifier les arguments | |
| Choisir les passages utiles | Lire uniquement ce qui est publié et valide aujourd'hui | Le responsable publie frais, conditions et modalités |
| Proposer 2 ou 3 formations | Calculer la compatibilité | Le candidat choisit |
| Proposer une préinscription | Vérifier compte, consentement, formation ouverte, doublon, limites ; créer le brouillon | **Le candidat confirme explicitement**, puis soumet lui-même son dossier |
| Passer la main | Enregistrer la demande | Un conseiller répond |
| *Jamais* : admission, évaluation finale, équivalence | | L'équipe décide |

Le responsable de chaque établissement choisit aussi les sources et les outils ouverts à l'agent.

## Déroulement d'un message

1. Langue, mémoire de session, intentions (règles).
2. Une confirmation est-elle attendue ? « Oui » exécute, « non » annule, tout autre message abandonne l'opération.
3. Choix de l'outil par les règles. Question libre : recherche dans les sources.
4. Si les règles ne reconnaissent rien, ou si la recherche ne trouve rien, le LLM peut choisir **un** outil (`LLM_ENABLED=true`).
5. `agent_tools.run()` contrôle, exécute, journalise.
6. Le résultat devient la réponse, avec ses sources, et sert de contexte au message suivant.

| Outil | Rôle | Modifie des données |
|---|---|---|
| `rechercher_information` | Recherche RAG dans les passages officiels | non |
| `consulter_fiche` | Conditions, frais, paiement, débouchés, durée | non |
| `comparer_formations` | 2 ou 3 formations | non |
| `recommander_formations` | Pistes selon le profil | non |
| `creer_preinscription` | Crée un brouillon | **oui** |
| `transferer_conseiller` | Passe la main, toujours actif | non |

## Sécurité

| Contrôle | Règle | Réglage |
|---|---|---|
| Outils | Liste fermée, arguments typés, rien de plus accepté | code |
| Rôle | L'écriture exige un compte candidat ; un visiteur n'en dispose pas | code |
| Configuration | Par établissement, relue à chaque message | `/api/agent/config` |
| Appels par message | 4 au plus, jamais deux fois le même | `AGENT_MAX_CALLS_PER_TURN` |
| Appels par minute | 20 par compte | `AGENT_MAX_CALLS_PER_MINUTE` |
| Écritures par heure | 3 par compte | `AGENT_MAX_WRITES_PER_HOUR` |
| Confirmation | Message suivant uniquement, 10 min au plus ; « ok » est redemandé | `AGENT_CONFIRM_TTL_MINUTES` |
| Nouvelle vérification | Toutes les règles sont revérifiées au moment du « oui » | code |
| Panne | Le travail partiel est annulé | code |
| Trace | Table `agent_tool_calls`, plus le journal d'activité pour les créations | |

Les visiteurs sans compte ne sont pas enregistrés : leur limite reste celle par adresse IP. Le transfert à un conseiller n'est jamais bloqué par la limite par minute.

## API de configuration

Réservée au responsable de l'établissement et à l'administrateur.

| Route | Rôle |
|---|---|
| `GET /api/agent/config` | Configuration des établissements gérés par le compte |
| `GET /api/agent/config/{IIT\|ISB}` | Sources et outils : libellé, description, `enabled`, `locked`, `requires_confirmation`, `usable` |
| `PATCH /api/agent/config/{IIT\|ISB}` | Modifie seulement les éléments envoyés |

```json
PATCH /api/agent/config/IIT
{"sources": {"frais": false}, "tools": {"creer_preinscription": false}}
```

Sources : `catalogue`, `programmes`, `admissions`, `frais`, `paiement`, `documents`. Un élément inconnu ou verrouillé est refusé (422) et rien n'est enregistré.

Écrans : onglet **Assistant IA** du responsable (`/equipe/agent`) et menu **Outils de l'assistant** de l'administrateur (`/admin/outils`). Composant commun : `frontend/src/components/AgentToolsManager.tsx`.

`usable: false` signale un outil activé mais sans aucune source pour travailler.
