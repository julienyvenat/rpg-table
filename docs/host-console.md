# Console de l'hôte v1.2 (H-4 à H-7)

Compléments du 27/11/2026 au lot 5 (H-1 à H-3, voir [voice.md](voice.md)). La console reste
la vue MJ omnisciente en lecture seule de l'hôte. Elle ajoute quatre blocs : le journal du
MJ IA, les commandes, la relève et les réglages. L'hôte est un MJ humain de la campagne
(jeton `user`, rôle `gm` dans le hub). Le MJ IA (jeton de service de gm-agents), les joueurs
et la TV n'ont aucun accès à ces routes (403, 404 hors campagne).

Il n'y a qu'**un seul journal** et **un seul jeu de commandes**, quel que soit le MJ IA. Le MJ
IA interne et Claude MJ (YVE-71, voir [claude-gm.md](claude-gm.md)) sont reconnus par
`console.ai_actor`. L'hôte choisit lequel mène avec `POST console/ai/driver`.

## Journal du MJ IA (H-4)

`GET /api/v1/sessions/{id}/console/journal?limit=1..200` renvoie les entrées les plus récentes
d'abord. Le journal ne copie rien : il relit les écritures déjà durables de la table.

| `kind` | Source | Contenu |
|---|---|---|
| `state` | `StateEvent` du MJ IA | Changement de mode, notes, éléments, pions, combat, horloge, effets des règles |
| `roll` | `RollRecord` du MJ IA, et tout jet caché | `hidden: true` pour un jet caché aux joueurs |
| `message` | `ChatEvent` du MJ IA | Messages privés (`detail.to`) |
| `turn` | `Activity` `agent.*` et `action.*` | Tour du MJ IA interne : intention, règle citée, effets, narration, erreurs, file des actions |
| `rules` | `RulesResolution` du MJ IA | Issue et effets appliqués par le moteur de règles |
| `state` (`zone.placed`, `zone.applied`, `zone.cancelled`, `zone.revealed`, `zone.ended`) | `ZonePlacement` du MJ IA | Zones d'effet et pièges du MJ IA ou de Claude, une entrée par geste à sa date ; `hidden: true` pour un piège encore caché (YVE-73) |
| `referral` | `RulesReferral` | Effets renvoyés au MJ (RM-31), avec leur statut |
| `command` | `Activity` `console.*`, `StateEvent` `console.undo`, mode forcé | Interventions de l'hôte |
| `turn`, `roll`, `command` | `narration.published` du MJ IA, `HiddenRoll` du MJ IA, `ai.tool`, `ai.summary`, `ai.alert`, `narration.retracted` | Claude MJ (YVE-71) : narrations (retirables par `entry_id: narration/…`), jets demandés, lectures, résumé, alerte |
| `safety` | `x_card.played`, corrections (`action.queued` d'un tour `correction` ou `correction_forced`, `agent.correction.*`, `narration.retracted` d'une correction), `agent.resolution.warning` de la relecture, `StateEvent` `turn.undone` | Garde-fous (lot 6, GF-24) : voir [garde-fous](table-safety.md#journal-de-la-console-de-lhôte-lot-6-gf-24) |

Chaque entrée porte les champs suivants : `id`, `at`, `actor` (`ai`, `host`, `player`, ou `anonymous` pour une carte X),
`summary` (en français), `hidden`, `undone`, `undoable` et `undo_target`. L'interface relit
le journal au plus deux fois par seconde, à chaque événement WebSocket qui l'alimente. Elle
le filtre par « Actions du MJ IA », « Jets cachés », « Renvois au MJ », « Commandes » et « Garde-fous ». Les
consultations privées d'un MJ humain n'y figurent pas.

## Commandes (H-5)

| Route | Effet |
|---|---|
| `POST console/ai/suspend` `{operation_id, reason?}` | Le MJ IA est suspendu. Ses écritures sont refusées (409 `ai_gm_suspended`) en REST, en MCP et en WebSocket. Ses lectures restent permises. Le tour en cours reçoit une demande d'annulation. Les actions en file attendent la reprise. |
| `POST console/ai/take-over` | Suspension, plus `controller = human`. Les outils MJ reviennent sur la tablette de l'hôte, y compris la narration (`/narrations`). Les joueurs s'adressent à l'hôte : `POST /actions` renvoie 409 `human_gm_control`, et l'interface envoie l'action comme message. |
| `POST console/ai/resume` | gm-agents est repris d'abord (un échec donne 503 et rien ne change), puis la table. La file repart. |
| `POST console/ai/driver` `{operation_id, driver: internal\|claude, operator?}` | Choisir le MJ IA qui mène : l'interne, ou le Claude d'un MJ de la campagne (YVE-71). |
| `POST console/undo` `{operation_id, entry_id, expected_version}` | `action/…` : annule un tour du MJ IA en file ou en cours (annulation persistante habituelle). `state/…` : rétablit l'état qui précédait le **dernier** changement du MJ IA. Code 409 `undo_superseded` si un changement plus récent existe, 409 `undo_unavailable` pour un changement de l'hôte ou des effets des règles (les fiches vivent dans rpg-characters). |
| `POST console/undo-turn` `{operation_id}` | « Annuler le dernier tour » (garde-fous GF-14, GF-15) : retour à l'instantané pris avant le dernier tour de jeu du MJ IA. Voir [garde-fous](table-safety.md). 409 `undo_unavailable` (aucun tour, ou déjà annulé), 409 `turn_running` (un tour en file ou en cours). |
| `POST console/corrections/{action}/force` `{operation_id}` | Une correction refusée par le MJ IA s'applique quand même (GF-13) : tour `correction_forced` au nom de l'hôte, pour le personnage du joueur. |
| `POST /mode` | Forcer un mode : inchangé (lot 5), permis à l'hôte même pendant une suspension. |
| `POST /prepare` | « Réessayer » le lancement (OT-4) : le point idempotent « prépare-toi ». |
| `POST console/ai/retry` `{operation_id}` | « Réessayer » le dernier tour du MJ IA, échoué ou muet (Messages d'erreur guidés, lot 1) : voir [guided-messages.md](guided-messages.md), section « MJ IA muet ». |
| `POST console/ai/relieve` `{operation_id}` | « Passer à la relève » du fournisseur de la partie, puis rejouer le tour (même page). |

Réglages (`PATCH console/settings`) : `turn_pause_seconds` (10 à 600, 60 par défaut) est le délai avant que la table
passe le tour d'un joueur déconnecté en combat (messages guidés, lot 2, voir [guided-messages](guided-messages.md)).

Seule la table fait foi : la garde est dans `Hub.authorize` (`hub.gate`) et la file dans
`ActionStore.claim_action`. gm-agents est aussi prévenu (`POST /sessions/{id}/suspend` et
`/resume`, identité de l'hôte déléguée) et refuse tout tour suspendu (`session_suspended`).
La réponse indique `agents_synced`. Une commande rejouée avec la même `operation_id` rend son reçu
sans rien refaire : aucune annulation de tour, aucun appel à gm-agents (qui garde lui aussi un reçu par
opération). Les actions restées en file pendant la pause ne comptent leur délai d'attente qu'à partir de
la reprise.

Les joueurs reçoivent seulement un événement public `console.suspended`, `console.resumed`
ou `console.taken_over`, dont le payload vaut `{suspended, controller}`, sans motif ni
autre détail. Ils voient aussi `ai_control` dans `browser-context`. Leur écran affiche « Le
MJ IA est en pause » ou « L'hôte mène la partie ».

## Relève (H-6)

`PUT console/relief` `{order: [{kind: ai|claude|human, subject?}]}` enregistre l'ordre de
relève, de 6 entrées au plus. `ai` désigne le MJ IA interne, sans membre. `claude` et
`human` désignent un membre de la session. Les doublons et les non-membres donnent 422.

La bascule automatique (CM-21) est livrée par YVE-72 : voir [claude-gm.md](claude-gm.md), section « Relève
automatique annoncée ». La vigie annonce le suivant de l'ordre quand le Claude actif ne répond plus, et applique toute
relève annoncée après `TABLE_RELIEF_GRACE_S` (30 s par défaut). Les joueurs voient seulement `ai.handover`
(« Changement de MJ »). Les commandes :

- `POST console/relief/announce` `{to?}` : par défaut, annonce le premier de l'ordre comme MJ
  suivant. Accessible au MJ IA (jeton de service `table:write`) ou à l'hôte.
- `POST console/relief/decision` `{decision: cancel|choose, to?}` : l'hôte annule la relève
  annoncée ou choisit quelqu'un d'autre. Sans relève en cours, la réponse est 409
  `relief_not_pending`.

Une relève déjà annoncée n'est jamais écrasée par une nouvelle annonce (409 `relief_pending`) : l'hôte l'annule
ou la redirige d'abord. Un MJ IA suspendu n'annonce rien (409 `ai_gm_suspended`). Les événements de relève
(`console.relief_*`) restent réservés au MJ (`visibility: gm`). Les joueurs reçoivent seulement l'événement public
`ai.handover`.

### Relève du fournisseur de la partie (Fournisseurs d'IA en production, lots 4 et 5)

Le MJ IA interne tourne avec la clé d'un membre, choisie au hub par l'hôte avec un ordre de relève (rpg-hub
`docs/ai-providers.md`). Plafond atteint, clé refusée, crédit épuisé, accord retiré ou erreur du fournisseur : gm-agents
passe au fournisseur suivant de cet ordre et l'annonce à la table (`POST console/ai/provider-relief`, outil MCP
`report_provider_relief`, réservé au jeton de service gm-agents ; rpg-gm-agents `docs/member-providers.md`). Corps :
`{operation_id, reason: cap|withdrawn|key_refused|provider_error, at, from_provider?, to_provider?}`, chaque fournisseur
`{member, user_id, provider: claude_api|openrouter|claude_subscription, model, model_name}` ; jamais de clé ni de montant. Une
annonce rejouée (même opération) rend son reçu sans rien refaire.

| `to_provider` | Effet |
|---|---|
| clé d'un membre (`claude_api`, `openrouter`) | le MJ IA interne continue ; annonce « Le MJ IA continue avec la clé de Léa » |
| abonnement Claude d'un MJ de la campagne | le Claude de ce membre mène (comme `ai/driver`) ; « Changement de MJ » appliqué |
| abonnement Claude d'un membre qui n'est pas MJ, ou absent | l'hôte reprend la main (`controller: human`, `reason: provider_relief`), comme `ai/take-over` |

Les joueurs reçoivent `ai.provider_relief` (`outcome` et, sauf passage à l'hôte, le membre, la façon, le modèle et le
destinataire des échanges ; ni montant ni raison), plus `console.taken_over` ou `console.driver` et `ai.handover` quand la
main change. L'hôte reçoit `console.provider_relief` (horodatage, raison, fournisseurs précédent et suivant), qui entre
au journal (« Relève du fournisseur (plafond atteint) : clé de Marc → clé de Léa »). Un tour que gm-agents termine par
`ai_gm_handed_over` (plus de relève pendant le tour) finit en `action.failed` avec ce code ; sa trame d'erreur reste
réservée au MJ et le joueur lit « Le MJ IA a passé la main… », jamais une erreur technique. Quand le MJ IA interne reprend
la main après un passage de main (`ai/resume`, `ai/driver internal` ou relève de la vigie vers le MJ IA interne), gm-agents
repart du fournisseur principal (au premier tour qui lui est confié) et les écrans reviennent au choix du hub
(`browser-context.ai_provider_chosen`) ; une relève vers une clé reste affichée après une simple pause.

Tous les écrans savent qui fait tourner le MJ IA (FIP-21, FIP-22) : `browser-context` porte `ai_provider` (le choix du
hub, `ai_provider` du contexte de séance, puis la dernière relève ; `null` si l'hôte a repris la main), et l'écran du
joueur affiche « MJ IA : Claude Sonnet 5.5, clé de Marc · Les échanges de la partie sont envoyés à Anthropic. » (FR + EN).
Le salon du hub montre la même chose avant la partie, avec « Quitter la partie ».

MJ assistants (CM-19, YVE-72) : `POST console/ai/assistants {assistants: [sub…]}`. Ce sont les Claude d'autres MJ de la
campagne : ils proposent au principal sans parler à la table.

## Réglages de la partie (H-7)

| Réglage | Défaut | Consommé par |
|---|---|---|
| `return_delay_minutes` (5 à 120) | 15 | Retour au scénario du MJ IA (PS-16/17), voir [scenes.md](scenes.md) |
| `assistance.all` + `assistance.players{sub: bool}` | activée pour tous | Aide du joueur (CM-24, YVE-72) |

Le hub envoie ces réglages, choisis au lancement, dans `POST /prepare` (`settings`). La table
ne les applique qu'une fois : les changements faits ensuite dans la console l'emportent sur
« Réessayer ».

- `PATCH console/settings` : modification par l'hôte. Une valeur `null` dans
  `assistance_players` revient au réglage de tous. Un sujet qui n'est pas joueur donne 422.
- `GET console/settings` : lecture par le MJ (humain ou IA), avec `effective` par joueur.
- Outil MCP `get_game_settings` : même lecture pour le MJ IA.

## Données

La migration de schéma 13 ajoute deux tables (la 12 est celle des jets cachés) :

- `ConsoleState` : contrôle du MJ IA, relève et réglages ; une révision par commande ;
- `ConsoleReceipt` : reçus idempotents par `(session, acteur, operation_id)`. Une
  `operation_id` déjà utilisée par une autre commande de la table est refusée (409).

## Vérification

- `tests/test_console.py` (vrai hub, JWT réels) :
  - droits par rôle ;
  - suspension en REST, MCP et WebSocket ;
  - idempotence ;
  - journal (jets cachés, messages privés, mode forcé) ;
  - annulation ;
  - file suspendue puis reprise en main ;
  - relève ;
  - réglages ;
  - narration après reprise en main ;
  - migration 12 → 13.
- `tests/test_console_fake_gm.py` : vrai gm-agents avec le faux fournisseur réactif. Suspension,
  tour refusé par gm-agents, reprise, tour joué, journal complet.
- `tests/test_console_browser.py` : parcours tablette et 390 px de l'hôte, plus l'indicateur
  du joueur à 390 px. Captures : `docs/proofs/v12-console/`.
- `tests/test_provider_relief.py` (vrai hub) : relève annoncée par rôle sur les trames WebSocket, sans montant ; passage
  à l'hôte ; relève vers le Claude d'un MJ ; idempotence et droits ; `ai_provider` des écrans ; tour terminé par
  `ai_gm_handed_over` sans erreur technique. `tests/test_provider_relief_browser.py` : le joueur à 390 px voit le
  fournisseur, la relève annoncée puis l'hôte aux commandes.

La maquette validée (artefact Claude) n'a pas pu être lue depuis l'environnement de
développement. La console suit le texte du CDC v1.2 et la charte des vues MJ existantes.
