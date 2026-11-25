# Pause, reprise et fin de session

Sous `/api/v1/sessions/{uuid}` (MJ courant + `table:write`, `operation_id` UUID et `expected_version`, comme le combat) :

| Route | Effet |
|---|---|
| `POST /pause` | `running` → `paused` : sauvegarde de l'état (carte, jetons, tours/combat), des participants et d'un résumé du journal |
| `POST /resume` | `paused` → `running` : l'état sauvegardé à la pause est restauré à l'identique |
| `POST /end` | `running` ou `paused` → `ended` (terminal) : sauvegarde finale |
| `GET /lifecycle` | statut + dernière sauvegarde. MJ : état complet, participants, journal. Autres rôles : statut et état projeté seulement |

Chaque commande est un événement d'état séquencé (`state.updated`, `change.type` = `session.pause|resume|end`), commité dans
la même transaction que la sauvegarde (tables `sessionlifecycle`, `sessionsnapshot`, migration 10, après les schémas 7 à 9 de la réconciliation NAS) et que l'entrée de journal
hub (« Session paused/resumed/ended », outbox). Rejeu avec la même opération : même reçu, rien de nouveau.

Pendant `paused` et `ended`, chat, jets, états, battlemap, combat et actions MJ IA répondent `409` avec le code
`session_paused` / `session_ended` ; les lectures (état, événements, lifecycle) restent possibles. Transition impossible :
`409 session_running|paused|ended`. Une session sans ligne est `running`.

Le statut de la table est local : il ne modifie pas l'état de la séance côté hub.
Hors périmètre de cette version : commandes WebSocket et outils MCP équivalents ; interface.

## Actions MJ IA en file et worker

`claim_action` ne revendique rien si la table n'est pas `running` (pause ou fin) : les actions `queued` restent `queued`, le
dispatcheur ne lance aucun worker pour une table en pause/fin et le worker en cours s'arrête dès que le claim est refusé.
Entre le claim et l'annonce `action.running`, `start_action` revérifie le statut dans la même transaction que l'événement :
si la table a été mise en pause ou terminée entre-temps, l'action repasse en `queued` sans aucun appel au MJ IA. À la
reprise, les actions en file repartent dans l'ordre FIFO ; après `ended` (terminal) elles ne partent jamais.
Limite : un tour déjà démarré (`running`, flux ouvert vers le MJ IA) au moment de la pause va à son terme ; il n'est pas interrompu.
Une action restée en file au-delà de `queue_timeout` échouera (`queue_timeout`) à la reprise.
