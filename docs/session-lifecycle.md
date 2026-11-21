# Pause, reprise et fin de session

Sous `/api/v1/sessions/{uuid}` (MJ courant + `table:write`, `operation_id` UUID et `expected_version`, comme le combat) :

| Route | Effet |
|---|---|
| `POST /pause` | `running` → `paused` : sauvegarde de l'état (carte, jetons, tours/combat), des participants et d'un résumé du journal |
| `POST /resume` | `paused` → `running` : l'état sauvegardé à la pause est restauré à l'identique |
| `POST /end` | `running` ou `paused` → `ended` (terminal) : sauvegarde finale |
| `GET /lifecycle` | statut + dernière sauvegarde. MJ : état complet, participants, journal. Autres rôles : statut et état projeté seulement |

Chaque commande est un événement d'état séquencé (`state.updated`, `change.type` = `session.pause|resume|end`), commité dans
la même transaction que la sauvegarde (tables `sessionlifecycle`, `sessionsnapshot`, migration 7) et que l'entrée de journal
hub (« Session paused/resumed/ended », outbox). Rejeu avec la même opération : même reçu, rien de nouveau.

Pendant `paused` et `ended`, chat, jets, états, battlemap, combat et actions MJ IA répondent `409` avec le code
`session_paused` / `session_ended` ; les lectures (état, événements, lifecycle) restent possibles. Transition impossible :
`409 session_running|paused|ended`. Une session sans ligne est `running`.

Le statut de la table est local : il ne modifie pas l'état de la séance côté hub.
Hors périmètre de cette version : commandes WebSocket et outils MCP équivalents ; interface.
