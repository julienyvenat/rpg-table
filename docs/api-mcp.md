# API et MCP de la table

Le serveur HTTP est l'unique autorité active : REST, WebSocket et MCP HTTP
utilisent les mêmes contrôleurs, verrous de salle et transactions. Une seule
instance active est supportée. Les migrations sont exécutées au démarrage.
Un MCP stdio utilise ce serveur HTTP ; il ne crée pas une seconde salle en mémoire.

## Accès

Les clients serveur transmettent `Authorization: Bearer <JWT>` en HTTPS. Le jeton
vient du hub, audience `rpg-table`, typ `at+jwt` et signature RS256 vérifiés sur
le JWKS configuré. Aucun JWT n'est accepté dans une URL. Les appels MCP métier
refusent les cookies et tout en-tête Origin de navigateur. L'interface utilise le BFF SSO et les cookies
opaques locaux, avec contrôles Origin/CSRF des commandes de navigateur.

| Scope | Usage |
|---|---|
| `table:read` | État, événements, listes, observation WebSocket |
| `table:state` | Chat, actions de son PJ, déplacement autorisé, jets publics |
| `table:write` | MJ courant : carte, jetons, combat, jets secrets, narrations, consultations, médias |

Le rôle signé seul ne suffit pas : la table vérifie actuellement la campagne,
la séance et ses participants via le hub. Les affectations, propriétaires et
références sont contrôlés côté serveur, y compris après les lectures distantes.
Une exclusion, fermeture ou expiration bloque aussi les relectures de reçus.

## REST

La racine métier est `/api/v1/sessions/{uuid_hub}`. Une lecture ne crée jamais de
partie ; `POST /table` par le MJ effectue cette initialisation explicite.

| Groupe | Routes | Référence |
|---|---|---|
| État et reprise | `GET/PUT /state`, `GET /events`, `GET /presence`, `POST /chat` | [Salles](rooms.md), [protocole WS](websocket-v1.md) |
| Carte et jetons | `PATCH /map`, `POST /tokens`, `PATCH/DELETE /tokens/{uuid}`, `POST /tokens/{uuid}/move` | [Battlemap](battlemap.md) |
| Murs et vision | `PUT/GET /walls`, `POST /vision/explored` | [Vision](vision.md) |
| Dés | `POST/GET /rolls` | [Dés](dice.md) |
| Combat | `POST /combat/start`, `/combat/next`, `/combat/end`, `/combat/end-turn`, `/combat/spend` ; `GET /combat/readiness` (MJ) | [Combat](combat.md), [Modes](modes.md) |
| Modes et visibilité | `POST /mode`, `PATCH /fog`, `PATCH /notes`, `POST /elements`, `PATCH/DELETE /elements/{uuid}`, `GET /party` | [Modes de jeu](modes.md) |
| Cycle de vie | `POST /pause`, `/resume`, `/end`, `GET /lifecycle` | [Session](session-lifecycle.md) |
| MJ IA | `/agent-session`, `/agent-session/roster`, `/actions` et suivi par UUID | [Pont MJ IA](agents.md) |
| MJ humain | `POST /narrations`, `POST /consult/{narrator,arbiter,scene}` | [MJ humain](human-gm.md) |
| Médias et voix | `POST/GET /media`, `GET /media/{uuid}/file` | [Médias](media.md) |
| Télé (hôte) | `POST/GET /tv-pairings`, `DELETE /tv-pairings/{uuid}` ; page `GET /tv` | [Modes](modes.md#rattacher-la-télé-p-5) |
| Observateur | lectures de la télé seulement (`view=tv`), aucune écriture ni MCP, hors le chat des observateurs ; admis par le hub à chaque autorisation | [Observateurs](observers.md) |
| Moteur de règles | `POST /resolve`, `GET /referrals`, `POST /referrals/{uuid}/decision`, `POST /clock` | [Moteur de règles](rules-engine.md) |
| Carnet du joueur (relais rpg-characters) | `GET`/`POST /notebook`, `PATCH`/`DELETE /notebook/{uuid}`, `GET`/`PUT`/`DELETE /notebook/drafts` | [Carnet du joueur](notebook.md) |
| Portées et exceptions de portée | `POST /ranges`, `POST`/`GET`/`PATCH /range-requests`, `POST /range-requests/{uuid}/decision` | [Mesure des distances](measures.md) |
| Jets en un clic | `GET /roll-options?token=`, `GET`/`PUT /dice-mode` ; demandes du MJ : `check`, `secret`, `entered` de `POST /hidden-rolls` et `mode`, `entered` de `…/roll` | [Jets en un clic](one-click-rolls.md) |
| Effets visuels | `PATCH /effects`, `POST /effects/replay` (MJ humain) | [Effets visuels](visual-effects.md) |
| Dessin et pointeur | `GET /drawings`, `PATCH /player-drawing` (MJ) | [Dessin et pointeur](drawing.md) |

`GET /api/openapi.json` et `/api/docs` décrivent les modèles et les bornes.
`/healthz` et le MCP `service_info` sont publics. Les autres lectures restent
soumises à l'appartenance et à la projection de visibilité.

Les mutations portent un `operation_id` UUID stable. Une nouvelle tentative
réutilise ce même UUID et le même corps ; elle ne représente pas un nouveau jet
ou un nouvel effet. Modifier le corps ou réutiliser l'opération dans une autre
commande du même sujet/séance donne409. `expected_version` est obligatoire pour
les mutations d'état : en cas de conflit, relire l'état et laisser l'utilisateur
confirmer une nouvelle intention. Le client ne choisit jamais le résultat d'un dé,
un propriétaire, une initiative ou un effet de personnage.

Les erreurs REST ont le format `{error:{code,message,details:[]},request_id}`,
avec codes401/403/404/409/422/429/503 stables. Les détails ne contiennent aucun
secret, corps distant ou exception. `X-Request-ID` UUID est vérifié ou généré puis
propagé. Les réponses métier sont `Cache-Control: no-store`.

## MCP HTTP

Endpoint : `POST /mcp`, JSON-RPC2.0, `Accept: application/json, text/event-stream`,
`Content-Type: application/json`, Bearer serveur. Les erreurs métier ont
`isError:true` et la même enveloppe dans `structuredContent`. Les références de
source, langues et informations légales sont conservées dans les sorties autorisées.

| Outil | Arguments principaux | Autorité |
|---|---|---|
| `service_info` | Aucun | Public |
| `get_table_state` | `session_id`, `lang?` | read ; état projeté selon rôle courant |
| `move_token` | `session_id`, `token_id` UUID, `operation_id`, `expected_version`, `x`, `y`, `override_speed?`, `altitude_m?` | state PJ assigné révélé ou write MJ ; altitude selon rpg-rules, voir [battlemap.md](battlemap.md) |
| `set_token_altitude` | `session_id`, `token_id` UUID, `operation_id`, `expected_version`, `altitude_m` | write MJ ; correction sans règle (HA-4) |
| `roll` | `session_id`, `operation_id`, `expression`, `visibility?`, `reason?`, `lang?` | state pour public ; write MJ pour secret |
| `start_combat` | `session_id`, `operation_id`, `expected_version`, `token_ids` refs `token/UUID` | write MJ |
| `next_turn` | `session_id`, `operation_id`, `expected_version` | write MJ |
| `spend_action` | `session_id`, `token_id`, `resource` (pastille du module de règles, ex. `action`), `operation_id`, `expected_version`, `used` | MJ, ou joueur pour son PJ |
| `identify_token` | `session_id`, `token_id`, `operation_id`, `expected_version`, `identified` | write MJ |
| `end_combat` | `session_id`, `operation_id`, `expected_version` | write MJ |
| `set_mode` | `session_id`, `operation_id`, `expected_version`, `mode` narration/exploration/combat | write MJ |
| `get_party` | `session_id` | read ; PV publics, détails propriétaire/MJ, PNJ MJ |
| `reveal_element` | `session_id`, `element_id` UUID, `operation_id`, `expected_version`, `visibility?` | write MJ |
| `set_place_knowledge` | `session_id`, `location_id` (`location/<slug>`), `state` heard/visited/none | write MJ (service gm-agents accepté) ; carte du monde, voir [modes.md](modes.md) |
| `send_private_message` | `session_id`, `operation_id`, `to` (`characters:character/<uuid>` ou sujet), `text` (2000 max) | write MJ (service gm-agents accepté), voir [voice.md](voice.md) |
| `list_private_messages` | `session_id`, `after_seq?` | read MJ |
| `get_game_settings` | `session_id` | read MJ ; délai de retour au scénario et aide du joueur, voir [host-console.md](host-console.md) |
| `zone_catalog`, `list_zones` | `session_id`, `lang?` / `status?` | read ; zone cachée vue du MJ seul, voir [zones.md](zones.md) |
| `check_zone`, `place_zone` | `session_id`, `placement_id`, `template`, `user?`, `spell?`, `range_feet?`, `hidden?`, `effect?`, `operation_id` (placement) | write MJ, ou state PJ assigné pour son sort ; `hidden` et `effect` MJ seul |
| `apply_zone`, `cancel_zone` | `session_id`, `zone_id`, `operation_id`, `expected_version` et `targets` (application) | write MJ ; annulation par l'auteur ou le MJ |
| `move_zone`, `end_zone` | `session_id`, `zone_id`, `operation_id`, `template` (déplacement) | lanceur ou MJ |
| `reveal_zone` | `session_id`, `zone_id`, `operation_id`, `reason?` revealed/discovered | write MJ |
| `get_prepared_scenes`, `get_prepared_scene`, `get_unused_elements` | `session_id`, `scene_id` (`scene/<slug>`), `lang?` | read MJ ; contenu préparé MJ seul, voir [scenes.md](scenes.md) |
| `propose_upcoming_element` | `session_id`, `operation_id`, `element_id` (`prepared/<slug>`), `note?` | MJ IA + `table:write` ; propose au MJ humain un élément préparé de la scène en cours ou de ses suites (panneau « À venir », voir [scenes.md](scenes.md)) ; 409 `no_human_gm` sans MJ humain |
| `launch_prepared_scene`, `play_prepared_element` | `session_id`, `operation_id`, `scene_id` / `element_id` (`prepared/<slug>`), `lang?` | write MJ (service gm-agents accepté) |
| `add_live_content`, `improvise_element` | `session_id`, `operation_id`, `kind` narration/npc_line + `text` + `npc_id?` / `type` npc/location/scene + `name` + `description?` | write MJ ; réintégré dans le codex, marqué « improvisé » |
| `improvise_loot` | `session_id`, `operation_id`, `title`, `discovery?`, `items?` (`name`, `description`, `quantity`, `weight_lb`, `price`, `ref`, `identified`, `properties`), `coins?`, `lang` | write MJ ; butin improvisé (BU-9) écrit dans la version de la campagne, jamais diffusé ; rend `element_id` |
| `say_npc_line` | `session_id`, `operation_id`, `npc_id` (`npc/<slug>` ou `monster/<slug>`), `key?` (réplique fétiche) ou `text?`, `to?`, `lang?` | write MJ ; portrait et voix du PNJ, rend `event_id`, `voice` (line, cry, live, narrator…), `wait_ms`, voir [npc-speech.md](npc-speech.md) |
| `attach_npc_voice` | `session_id`, `event_id`, `operation_id`, `asset_ref` (voix rpg-media de la campagne) | write MJ ; voix clonée d'une réplique improvisée (`voice: live`) |
| `set_off_script` | `session_id`, `operation_id`, `off_script` | write MJ ; même effet que le bouton « Hors scénario » |
| `get_party_vision` | `session_id` | MJ ; par PJ : lumière, créatures vues ou en silhouette, portes connues (MV-29), voir [vision.md](vision.md) |
| `point_on_map` | `session_id`, `x?`, `y?`, `wall_id?` (un point en cases, ou le milieu d'un mur ou d'une porte) | MJ ; le signal du pointeur chez tous, rien n'est gardé (DP-10), voir [drawing.md](drawing.md) |
| `get_pinned_drawings` | `session_id` | MJ ; dessins épinglés partagés avec forme, cases et auteur, jamais un éphémère ni un privé (DP-11) |
| `get_map_walls` | `session_id` | MJ ; murs, portes (secrètes, `dc`), fenêtres, lumières, ambiance |
| `update_door` | `session_id`, `operation_id`, `expected_version`, `wall_id`, `door?` open/closed/locked, `discovered?` | write MJ |
| `use_door` | `session_id`, `operation_id`, `expected_version`, `wall_id`, `token_id` UUID, `method?` pick/force | MJ, ou joueur pour son PJ adjacent ; jet de rpg-rules à DD caché |
| `find_path` | `session_id`, `token_id` UUID, `x`, `y` | mêmes droits que `move_token` ; trajet qui contourne les murs (lot 6, MV-26) et le terrain difficile quand c'est moins cher, `movement_cells` : déplacement dépensé, terrain difficile compris ; `409 move_blocked` sans passage |
| `toggle_light` | `session_id`, `operation_id`, `expected_version`, `on`, `light_id?` ou `token_id?` | MJ ; joueur pour la lumière portée par son PJ |
| `set_ambiance` | `session_id`, `operation_id`, `expected_version`, `ambiance` clock/day/dusk/night/underground/null | write MJ |
| `set_music_ambiance` | `session_id`, `operation_id`, `expected_version`, `ambiance` (mode, ton ou taverne, [pupitre d'ambiance](ambiance.md)) | write MJ ; 409 `ambiance_locked`, 409 `human_gm_present` (campagne à MJ humain : le MJ IA suggère seulement) |
| `report_provider_relief` | `session_id`, `operation_id`, `reason` cap/withdrawn/key_refused/provider_error, `at`, `from_provider?`, `to_provider?` (`{member, user_id, provider, model, model_name}`) | service gm-agents seul ; relève du fournisseur de la partie, voir [host-console.md](host-console.md) |

Un MJ IA suspendu par l'hôte (console, H-5) reçoit `isError:true` avec le code `ai_gm_suspended` pour toute
écriture ; ses lectures restent permises.

Les booléens et nombres sont stricts. Les champs inconnus sont refusés ; les
références et versions passent par les mêmes DTO et règles que REST. Le MCP ne
contourne ni les budgets de déplacement ni la confidentialité d'un jet secret.

## MCP stdio

`rpg-table mcp` lit `RPG_TOKEN_FILE`, fichier privé régulier0600 possédé par le
processus, sans lien symbolique. `TABLE_SERVICE_ORIGIN` fixe le serveur HTTP ;
HTTPS est requis sauf loopback dans le mode de développement explicite.
Le jeton ne figure ni dans la commande, ni dans les arguments d'outil, ni dans les
logs. Les erreurs d'authentification sont fermées ; aucun stockage local alternatif
ou dé de secours n'est utilisé si HTTP est indisponible.

## Vérification

Les tests de salle, état, dés, battlemap et combat comparent REST/MCP aux reçus
persistants ; `tests/test_dice_stdio.py` prouve la diffusion auprès des vrais peers
HTTP via le transport stdio. Les intégrations réelles gm-agents utilisent ce même
serveur pour les dés et les effets, et vérifient l'absence de doublon en reprise.
La revue finale inclut l'interface SSO, les médias et un rebuild Docker du code final.

## Outils de la passerelle Claude MJ (YVE-71)

`claude_find_sessions`, `claude_wait_for_event`, `claude_current_state`, `claude_session_summary`, `claude_narrate`,
`claude_write_summary`, `claude_log_tool` et `claude_send_note` (YVE-72) sont appelés par la passerelle de gm-agents
(jeton de service, MJ de la campagne). Chaque appel porte `operator_sub`, le membre que l'hôte a désigné, comme MJ
principal ou comme MJ assistant. Voir [claude-gm.md](claude-gm.md).
