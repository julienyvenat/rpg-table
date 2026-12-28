# rpg-table — spécification v1

Statut : cible de développement, tâche 01. Les fonctionnalités décrites ne sont
pas encore livrées par le squelette. Protocole : [WebSocket v1](websocket-v1.md).
Contrats normatifs : [conventions communes](../../docs/conventions-inter-services.md),
[identité](../../docs/identity-v1.md), [sessions hub](../../rpg-hub/docs/sessions.md),
[journal hub](../../rpg-hub/docs/journal.md),
[appartenance hub](../../rpg-hub/docs/campaigns.md).

## Responsabilités et décisions

Table possède la partie interactive : salles par session hub, présence locale,
chat, état persistant de carte et jetons, dés autoritaires, combat, diffusion
filtrée des tours IA et interface de jeu. FastAPI, SQLModel, SQLite en local,
PostgreSQL en production ; migrations versionnées avant toute évolution publiée.
Un seul processus ASGI propriétaire des salles en v1 ; plusieurs workers ou
réplicas sont refusés au lancement. Aucun accès aux bases des services frères.

Le hub possède comptes, campagnes, sessions, participants et journal durable.
Characters possède choix et état des PJ ; codex possède lore et modèles de PNJ ;
rules les règles et bonus calculables ; media les fichiers et jobs ; gm-agents
les tours IA. Table conserve leurs références, pas une seconde fiche ni une
copie du lore privé. Les appels réseau passent par des façades typées à origine
fixe ; pas d'URL distante fournie par le client. Les accès métier de gm-agents
à table passent par MCP. Les façades REST/MCP/WS appellent le même service
métier et les mêmes contrôles d'accès.

Sources historiques : AIGM `backend/src/main.py` (salles, branche MJ humain,
`/battle`, `/endbattle`), `engine/tools.py`, `engine/dice_tool.py`,
`frontend/src/hooks/useGameWebSocket.ts`, `BattleMap.tsx`, `Play.tsx`.
Ces sources servent à reprendre les usages, pas leurs failles : aucun JWT en
query string, aucune identité de joueur déclarative, aucune appartenance
supposée, aucun résultat de dé client ou LLM.

## Identité et autorisation

Audience entrante `rpg-table`. Vérificateur RS256 copié du module de référence
plateforme : typ `at+jwt`, kid, issuer exact, audience unique, sub typé,
roles/campaigns/scope conformes, jti UUID et dates entières `iat <= nbf < exp`.
TTL utilisateur <= 900 s, machine <= 300 s, aucune tolérance temporelle.
Issuer production `https://hub.jdr.yvenat.eu` ; JWKS HTTPS configuré, timeout
5 s, 64 Kio, 8 clés maximum, cache 300 s et un rafraîchissement kid inconnu
par 30 s. Ignorer jku/x5u. Aucun fallback permissif ; cache expiré = refus.
Issuer dev `urn:rpg:dev:local` seulement sous activation explicite hors
production ; clé/JWKS local interdit en production. Jetons jamais journalisés.

REST/MCP HTTP : Bearer sous TLS. Stdio : fichier privé `RPG_TOKEN_FILE`,
rechargé et validé avant chaque outil protégé. `service_info` et santé publics.
Le serveur ne fabrique aucun jeton utilisateur. Jetons sortants dédiés à chaque
audience, obtenus côté serveur auprès du hub par client service authentifié ;
aucun secret machine ni JWT transmis au navigateur.

| Scope table | Usage |
|---|---|
| `table:read` | État, historique visible et présence |
| `table:state` | Connexion, chat, jets publics, déplacement autorisé, actions joueur |
| `table:write` | Carte, jetons, phase, combat, narration officielle, secrets, consultations et médias |

`table:write` ne remplace pas `table:read` ou `table:state` ; chaque opération
indique son scope. Le rôle MJ courant est obligatoire en plus de `table:write`.
Le service gm-agents dispose de `table:read/state/write` uniquement pour ses
campagnes allouées ; pas de droit implicite de propriétaire. Admin global sans
appartenance n'accède à rien. Les services ne peuvent se présenter comme un PJ.

Connexion WS, chaque écriture et chaque action MJ vérifient l'appartenance
actuelle via `GET hub /api/v1/identity/check?subject=…&campaign_ref=…`, avec
un jeton machine `rpg-hub`, scope `hub:membership` et allocation courante gm.
Le hub doit renvoyer le même subject/campaign_ref, active=true et le rôle
attendu ; indisponibilité = 503, jamais validation par le seul claim périmé.
Les lectures privées peuvent utiliser les claims jusqu'à expiration, avec
projection par rôle. Une ressource privée inaccessible répond 404.

La session et son contexte sont lus auprès du hub avec `hub:read`. Les routes
hub utilisent le slug UUID ; table conserve `hub:session/<uuid>` et
`hub:campaign/<uuid>` comme références externes, et `campaign/<uuid>` dans les
claims/check d'identité. Aucune conversion approximative depuis un nom.
Seule une session `running` accepte le jeu ; `closed` reste lisible selon droits.
Le contexte hub fournit univers, édition, gm_type et roster présent ; le PJ
agissant doit correspondre à l'assignation hub actuelle du sujet. Le MJ peut
jouer sans fiche. Changement de roster = revalidation, aucune confiance dans
`actor_ref`, `owner_sub`, `role`, visibilité ou identifiant émis par le navigateur.

Les sockets ferment à exp, même inactives. Appartenance revalidée avant chaque
commande et avant livraison d'un événement privé ; heartbeat au plus 30 s pour
les sockets inactives. Exclusion/désactivation/fermeture de session retire la
connexion ; aucun événement privé ultérieur ne lui est livré. Un contrôle avant
livraison couvre les trames déjà en file de l'écran, toutes produites avant lui :
une reprise à 0 rejoue son historique sans un aller-retour au hub par trame. La présence
locale ne remplace pas les participants hub : `PUT /sessions/{uuid}/presence`
est envoyé par l'humain via son identité hub dédiée, heartbeat < 90 s.
Le SSO table émet un JWT audience rpg-table qui ne peut pas appeler cette
route hub:state ; table ne peut pas non plus y substituer son jeton machine
(route humaine uniquement). Le parcours réel de renouvellement via le hub
reste à prouver aux tickets02/10 ; s'il empêche le fonctionnement bout en
bout, noter le blocage technique et sa reproduction, sans élargir l'audience
ni exposer de JWT navigateur. Le contexte est paginé (max200) : parcourir
toutes les pages nécessaires pour vérifier une assignation, pas seulement
la première page de50 participants.

## Données et transactions

Identifiants locaux `<type>/<slug>` stables, types/slugs conformes aux
conventions ; UUID comme slug technique, jamais réattribué après suppression.
Toutes les dates persistées sont UTC. Schémas d'entrée/sortie distincts des
modèles SQLModel ; champs inconnus refusés. Références rules avec edition_id
épinglé ; références canoniques characters/codex/media conservées.

| Modèle | Champs principaux et invariants |
|---|---|
| TableSession | id `table/<uuid>` (slug hub), hub_session_ref, campaign_ref, universe_ref, edition_id, gm_type `ai`/`human`, phase `narrative`/`combat`, version >=1, event_seq, created_at/updated_at |
| MapState | table_id unique, asset_ref media nullable, width/height 1..200 cases, cell_size 16..256 pixels, distance_per_cell >0, unit `ft`/`m`, grille carrée v1 |
| Token | id `token/<uuid>`, table_id, source_ref characters/codex, owner_sub serveur nullable, x/y entiers dans grille, size 1..4 cases, visibility `public`/`gm`, name {en,fr}, asset_ref nullable, version |
| CombatState | table_id unique, round >=1 si actif, active_token_id, ordre stable de token_id, initiative/bonus et source/citation, version |
| Roll | id `roll/<uuid>`, table_id, actor_sub, expression normalisée, termes/résultats bruts, dés retenus, modifier, total, visibility `public`/`gm`, operation_id, created_at |
| TableEvent | id `event/<uuid>`, table_id, seq monotone, type, payload, visibility, actor_sub, operation_id, created_at |
| Operation | table_id + actor_sub + operation_id uniques, hash de commande, résultat persistant ; même identifiant/contenu rend résultat, contenu différent =409 |
| JournalOutbox | event_id UUID, table_id, entrée hub immuable, status pending/sent, tentatives ; transaction avec événement source |
| AgentTurn | action_id, table_id, actor_sub, mode, gm_session_id, operation_id distant, état queued/running/completed/failed/cancelled, last_upstream_seq |
| BrowserSession | hash cookie opaque, sub, JWT chiffré au repos ou stockage privé, exp, state/PKCE temporaire et CSRF ; jamais exposé comme modèle métier |

Une mutation de table, sa version, son événement, son résultat idempotent et
l'outbox sont validés dans une transaction. `expected_version` obligatoire
sur modifications de l'état ; concurrence ->409 sans écriture ni diffusion.
Rejouer une opération terminée vérifie l'autorisation actuelle avant lecture
du reçu. Le dé est tiré une seule fois, conservé avec l'opération ; rollback
ne publie aucun résultat. Ordre transactionnel par table ; contraintes SQL
uniques protègent version/séquence/operation_id. Diffusion après commit.

Snapshot et événements sont projetés par destinataire avant sérialisation,
y compris reconnexion, historique, total, MCP et erreurs. Aucun jeton caché,
initiative secrète, jet secret, consultation ou URL privée dans une vue joueur.
Les séquences publiques peuvent avoir des trous ; elles ne permettent pas de
lire les événements privés. Le snapshot décrit uniquement les champs visibles.
Historique table conservé en v1 ; aucune purge avant définition d'une politique.

## API REST cible

Préfixe `/api/v1`. Chaque opération protégée reçoit l'identité serveur.
`lang=en|fr`, défaut en, autre langue ->422 ; utilisateur monolingue inchangé,
repli EN indiqué par content_lang. Listes : limit1..200 défaut50, offset>=0,
`items,total,limit,offset,lang`, filtrage avant total/pagination, tri seq puis id
pour événements/jets et id pour tokens/présence. Filtres inconnus ->422.
Les collections embarquées dans snapshot (<=200 tokens) sont bornées explicites.

Chemins ci-dessous relatifs à `/api/v1/sessions/{hub_uuid}` ; ids de token
passés comme slug UUID dans les routes, identifiant canonique dans les données.

| Méthode et chemin | Entrée / sortie | Scope et droit |
|---|---|---|
| GET `/state` | snapshot projeté, version et last_seq | read, membre |
| PUT `/state` | opération/version, état complet validé ; reçu | write, MJ |
| GET `/events`, `/rolls`, `/presence` | page visible ; events after_seq>=0 optionnel | read, membre |
| POST `/chat` | operation_id, text 1..2000 ; message confirmé | state, humain membre |
| PATCH `/map` | operation_id, expected_version, asset_ref/grille | write, MJ |
| POST `/tokens` | operation_id, expected_version, source_ref/position/visibilité | write, MJ |
| PATCH/DELETE `/tokens/{uuid}` | opération/version ; reçu | write MJ ; déplacement seul selon règle ci-dessous |
| POST `/tokens/{uuid}/move` | opération/version, x,y ; reçu | state propriétaire du PJ ou write MJ |
| POST `/rolls` | opération, expression <=128, visibility, reason <=200 | state, membre ; secret = write MJ |
| POST `/combat/start` | opération/version, token_ids ; initiatives serveur | write, MJ |
| POST `/combat/next`, `/combat/end` | opération/version ; reçu | write, MJ |
| POST `/actions` | opération, text, character_ref ; action_id 202 | state, propriétaire PJ |
| DELETE `/actions/{uuid}` | annulation explicite ; reçu | state auteur ou write MJ |
| POST `/narrations` | opération, text ; événement officiel | write, MJ humain |
| POST `/consult/{narrator,arbiter,scene}` | opération, text, contexte borné ; action_id | write, MJ humain |
| POST `/media` | opération, asset_ref/job_ref, kind, visibility | write, MJ |

Chargement initial crée la table seulement par commande MJ explicite (POST
`/api/v1/sessions/{uuid}/table`, scope table:write, contexte hub validé), jamais par GET.
`service_info`, `/healthz`, `/api/docs`, `/api/openapi.json` restent publics.
UI `/sessions/{uuid}` hors préfixe API ; websocket décrit séparément.

Erreurs communes `{error:{code,message,details:[]},request_id}` pour toutes
les erreurs applicatives REST, 404/422/500 compris. Codes/statuts communs :
400 bad_request,401 unauthorized (+WWW-Authenticate),403 forbidden,
404 not_found,409 conflict,422 validation_error,429 rate_limited
(+Retry-After),500 internal_error,503 service_unavailable. Messages génériques
sans entrée brute, token, SQL ni exception distante. Réponses privées no-store.
UUID X-Request-ID généré/validé et propagé aux appels sortants.

## Règles de jeu v1

Dés : grammaire additive signée `NdM` ou entier, par exemple `d20+1d4-2` ;
au moins un dé, N1..100, M2..1000, <=100 dés et <=20 termes au total,
modificateur absolu <=10000. Suffixe adv/dis uniquement `1d20[+/-K]` :
2d20 bruts, meilleur/pire retenu, bonus appliqué une fois. Analyse complète,
pas eval, aucune expression tronquée ou suffixe ignoré. RNG `secrets`, aucune
graine client en production. Historique séparé public/MJ ; secret MJ seulement.

Déplacement : case entière, empreinte entière dans grille ; propriétaire
peut déplacer uniquement son PJ révélé actuellement assigné au roster ; MJ
peut déplacer tous les jetons. Mode narratif = placement libre. En combat,
seul jeton actif pour le joueur, distance Chebyshev cumulée par tour <= vitesse
validée depuis characters (conversion par distance_per_cell). Pas de traversée
bloquante ni attaque d'opportunité automatiques v1. Le MJ peut outrepasser la
vitesse explicitement, événement marqué comme placement MJ. Zoom/pan locaux.

Combat : MJ seul déclenche et termine, aucune commande texte spéciale
implicite. Bonus PJ lu/calculé depuis characters + règles de l'édition ; PNJ
via codex/rules. Donnée manquante ->422 insufficient_data, aucun bonus inventé.
Initiative = d20 + bonus ; ordre décroissant total puis bonus, puis token_id
stable. Round commence à1 ; next avance, rebouclage incrémente round et remet
le budget de déplacement à zéro. Retrait actif passe au suivant sans double
tour ; dernier combattant retiré termine combat. Fin ->narrative, conserve
carte/positions et historique. PV/conditions PJ restent chez characters.

## Façades et intégrations

Hub : identité actuelle, contexte/roster/session et journal. Les messages
publics, narrations, jets et effets vont dans `/sessions/{uuid}/journal`
(scope machine réel `hub:append`, audience rpg-hub ; ne pas utiliser l'ancien
exemple `hub:append_log`). `event_id` UUID stable issu de TableEvent, type
message/narration/roll/effect, visibility public/gm/owner, texte <=16000,
data <=32 Kio. L'auteur hub est service/table ; auteur humain de la commande
est une donnée de provenance vérifiée côté table. Une outbox persistante
réessaie avec même event_id ; coupure hub ne perd pas une écriture déjà commitée.
Le chat affiche pending/sent, jamais « journalisé » avant accusé hub. Membership
injoignable empêche en revanche toute nouvelle écriture. État pending repris
au redémarrage, tentative bornée puis backoff plafonné ; conflit contenu =
échec explicite à inspecter, jamais remplacement silencieux.

Characters/codex/rules : clients typés avec références canoniques, validation
de campagne/édition et projection source avant réception joueur. Le consommateur
conserve license/attribution/sources/modifications des contenus ; l'UI affiche
le texte légal sans le réécrire. Aucune licence inventée sur résultat technique.

GM-agents : façade HTTP authentifiée vers API existante, création d'une session
IA et mapping table→gm_session_id persistant, références adaptées à la frontière
(codex:universe/x → universe/x seulement si schéma amont le demande).
`POST /sessions/{id}/turns` SSE ; operation_id stable ; acteur dérivé du roster,
mode dérivé du hub. File FIFO bornée20 par table ; une action active, limite
2 en attente par sujet ; saturation429. Délai de démarrage60s, tour120s,
timeout lecture15s ; annulation n'annule jamais un effet déjà appliqué.
Après rupture SSE, relire le tour par API avec son identifiant ; ne jamais
relancer aveuglément une résolution. Faute de reçu distant, marquer incertain
et demander réconciliation avant nouveau tour. Les événements upstream sont
validés, dédupliqués et projetés ; les événements gm restent MJ seulement.

En mode MJ humain, chat/narration ne déclenchent aucun agent. Consultations
`/consult/narrator`, `/consult/arbiter`, `/consult/scene` conseillent seulement,
résultat privé au MJ ; aucune application automatique d'effet ni publication.
Le MJ publie explicitement sa narration/révélation. En mode IA, effets validés
par gm-agents ; table ne les réapplique pas.

Media : asset_ref plutôt qu'URL arbitraire, get_job/get_asset avec autorisation
courante, polling borné jusqu'à done/error ; événements scene.ready,
map.updated, audio.ready seulement après résultat validé. URLs signées ne sont
pas persistées dans historique ni logs ; résolution autorisée à chaque lecture.
Voix désactivée par défaut, double opt-in session hub + lecteur navigateur ;
erreur audio ne bloque pas chat/combat. Génération via service media uniquement.

Dépendances : HTTP5s, réponses <=256Kio sauf flux SSE borné par événement,
origines fixes HTTPS, pas de redirection ni proxy d'environnement. Aucun
fallback en données factices en production. Les doubles sont injectés par tests.
Les contrats frères non disponibles sont signalés en blocked dans le ticket
concerné ; aucun développement dans leurs dépôts sans tâche explicite.

## MCP

SDK Python officiel `mcp`, Streamable HTTP `/mcp` sans redirection, lifespan
FastAPI ; stdio `rpg-table mcp`, logs stderr seulement. Les outils appellent
le même service que REST/WS ; paramètres inconnus/langue/limites invalides
refusés. Aucun outil ne prend de subject ou rôle faisant autorité du client.

| Outil | Arguments principaux | Effet / contrôle |
|---|---|---|
| service_info | aucun | technique public |
| get_table_state | session_id, lang | projection, table:read |
| move_token | session_id, token_id, x,y, expected_version, operation_id | déplacement, table:state ou MJ table:write |
| roll | session_id, expression, visibility, reason, operation_id, lang | jet persistant, table:state (+table:write et rôle MJ pour secret) |
| start_combat | session_id, token_ids, expected_version, operation_id | initiatives persistées, table:write/MJ |
| next_turn | session_id, expected_version, operation_id | prochain tour, table:write/MJ |

Descriptions indiquant quand appeler et effets d'écriture. Erreur métier MCP
isError=true, code commun dans contenu structuré, pas enveloppe HTTP ; erreur
protocolaire selon SDK. Résultats sous licence portent les mêmes sources que REST.

## UI et exploitation

Reprise des usages Play/BattleMap/hook, adaptée au protocole versionné ;
vue390px, chat confirmé/dédupliqué, reconnexion avec snapshot, grille et jetons,
initiative, panneaux MJ exclus des données joueur, image/voix et attribution.
SSO Authorization Code PKCE S256 hub : état/verifier liés à session serveur,
code60s consommé une fois, URI exacte, cookie __Host-rpg-session opaque Secure,
HttpOnly, SameSite=Lax, Path=/ sans Domain. Pas localStorage/JWT navigateur.
Cookies : Origin exact et CSRF pour actions ; Origin WS vérifié avant accept.
Logout détruit session locale ; expiration ferme socket ; réauthentification
hub nécessaire. Le cookie de dev porte un autre nom et reste loopback.

Logs JSON UTF-8 sur stderr : timestamp UTC Z,level,service,event,message,
request_id ; route modèle/statut/duration_ms autorisés. Exclure headers,
query, corps, prompts, voix, signed URLs et exceptions brutes. UI échappe
chat/narration ; aucun HTML non filtré. Taille message WS64Kio ; débit10/s,
burst20 par sujet ; file socket100 événements, lecteur lent fermé1013 puis
resynchronisation. TLS au proxy, origines explicites, aucun wildcard CORS.

Image Docker multi-étapes non root, healthz, volume données, configuration par
environnement, .dockerignore, compose local raccordable net-multimedia/Traefik.
Construire et démarrer localement avant PASS ; aucune mise en ligne v1.

## Phases et preuves de livraison

01 spec + revue ; 02 JWT hub réel/JWKS rotation/membership, salles/chat/outbox
et revue sécurité ; 03 état/reconnexion/transactions ; 04 dés/MCP ; 05 battlemap ;
06 combat + revue conception ; 07 pont IA/file/annulation ; 08 MJ humain ;
09 media/voix ; 10 UI/SSO et Playwright deux joueurs ; 11 façades complètes ;
12 image construite/démarrée ; 13 revue finale contre objectif par reviewer.
Chaque ticket : tests, checklist réalisée, commit thématique, review indépendante,
corrections commitées, puis done et AUTO-DOC par reviewer uniquement.

Preuves requises : isolation deux campagnes/salles ; non-membre/admin/service
non alloué ; mauvaise audience/issuer/algorithme/expiration et rotation vrais JWT
hub ; exclusion après connexion et avant diffusion ; projection sans sentinelle
secrète sur REST/MCP/WS/replay/totaux ; rollback/doublon/conflit sous concurrence ;
redémarrage snapshot/outbox ; dés bornes/grammaire/secret/adv-dis ; initiative
et budgets ; panne SSE/relecture/annulation ; voix opt-in ; attribution ;
erreurs404/422/500 ; logs sans secrets ; stdio sans texte parasite ; viewport390
et deux joueurs avec reconnexion ; SQLite puis PostgreSQL avant conformité prod.

## Questions ouvertes et hors v1

Aucune décision Julien requise pour écrire cette cible. Pas de modification
silencieuse des contrats frères : leurs écarts d'intégration sont des blocages
techniques à documenter dans les tâches dépendantes avec reproduction. Sont
notamment à prouver : allocation hub des scopes table/GM, roster/context en
identité machine, projection joueur codex, association PJ/campagne, branchement
roll distant dans gm-agents (actuellement outil local provisoire). Un client
factices ne constitue pas une preuve d'intégration de ces points.

Hors v1 : scaling multi-processus, grille hexagonale, brouillard/ligne de vue,
pathfinding/collisions automatiques, moteur exhaustif d'attaques et réactions,
édition des choix PJ, modification lore, révocation JWT instantanée globale,
chat vocal temps réel, hébergement public et politique de purge des historiques.
Toute question produit nouvelle exigeant Julien passe le ticket human_decision
avec question précise ; tout obstacle technique reproduit passe blocked.

Livraison04 : [dés autoritaires](dice.md). get_table_state est exposé dès04
pour que le consommateur vérifie la liaison authentifiée à la session hub ;
la façade complète reste suivie en11. La bascule effective de gm-agents
est suivie par son ticket15, dépendance explicite de la clôture04.
