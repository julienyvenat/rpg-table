# WebSocket table v1

Cible : `/api/v1/sessions/{hub_uuid}/ws`, sous-protocole obligatoire
`rpg-table.v1`. Incompatible => fermeture1002. TLS en production. Pas de JWT,
code OAuth ou identité en URL ni dans le sous-protocole. Session hub running,
roster et appartenance sont vérifiés avant adhésion à une salle.

## Connexion

Navigateur : cookie opaque de la session SSO locale ; Origin exact obligatoire
avant accept, pas d'Origin absent/null. Backend/MCP distant : Bearer header
(sans cookie et sans Origin navigateur), JWT vérifié audience rpg-table.
Pas de mélange ambigu cookie/Bearer. L'identité, rôle et PJ viennent du serveur.

Le premier message est `resume` sous5s, sinon fermeture1008 :

```json
{"v":1,"type":"resume","request_id":"<uuid>","payload":{"after_seq":0,"lang":"en"}}
```

Langue en/fr, défaut en ; after_seq entier>=0. `view:"tv"` (facultatif) demande la
projection publique de l'écran commun, quel que soit le compte connecté ([modes](modes.md)). Le serveur vérifie
l'autorisation puis envoie `session.ready`, un snapshot projeté `state.snapshot`
et les événements visibles après after_seq. Sous verrou de table, il capture
la borne S du snapshot ; rejoue les événements visibles <=S et >after_seq,
puis libère les événements live >S. Le client remplace son état par le snapshot,
ne réapplique pas à celui-ci les mutations de replay <=S ; le replay sert
l'historique. Les doublons event_id sont ignorés. after_seq>S => erreur conflict
avec resync_required, reconnexion after_seq0. Pas d'hypothèse de séquences
contiguës, les secrets produisent des trous. Reconnexion = droits revérifiés.

## Enveloppes

Commande : objet strict `{v:1,type,request_id:UUID,payload:{…}}`.
Mutations : payload porte operation_id UUID ; état versionné expected_version.
request_id identifie une tentative, operation_id le même effet après retry.
Ne pas changer operation_id lors d'une reconnexion. Voir [spec](spec-v1.md)
pour bornes, scopes, modèles, idempotence et droits de chaque opération.

Réponse technique : `{v:1,type,request_id,payload}`. Événement durable :
`{v:1,type,event_id,seq,created_at,payload}`, champs émis par serveur, dates UTC Z.
Aucune identité/visibilité déclarative ne fait autorité. `ack` privé confirme
la commande avec operation_id, event_id et version ; l'événement est envoyé
aussi à l'auteur et dédupliqué. Un ack perdu ne justifie pas un nouvel effet.

| Commande | Payload et événement |
|---|---|
| ping | objet vide, ou `latency_ms` (entier 0..60000 : aller-retour ping→pong précédent mesuré par le client) ; valeur invalide ignorée ; pong privé |
| timing | `kind` (`table_open` ou `view_switch`), `duration_ms` (entier 0..120000) mesurés par le navigateur (accès rapide aux tables, lot 1) ; gardés une heure en mémoire, sans identité, pour `/healthz` (`metrics.timings`) ; aucun ack ni événement |
| state.replace | opération/version, état complet validé ; state.updated |
| chat.send | operation_id,text,to? (privé : `gm`, ou sujet si MJ) ; chat.message |
| token.move | operation_id,expected_version,token_id,x,y ; token.moved |
| map.update | opération/version,asset_ref,grille ; map.updated |
| token.create/update/delete | mêmes données REST ; token.created/updated/deleted |
| roll.request | operation_id,expression,visibility,reason ; roll.result |
| combat.start/next/end | opération/version,token_ids pour start ; combat.updated |
| combat.end_turn | opération/version ; propriétaire du jeton actif ou MJ ; state.updated |
| combat.spend | opération/version, token_id, resource, used ; propriétaire du PJ ou MJ ; state.updated |
| mode.set | opération/version,mode ; state.updated (change.type mode.set) |
| effects.set | MJ humain ; opération/version, `enabled` et/ou `reduced` ; state.updated (change.type effects.set) |
| screen.set | MJ humain ; opération/version, `mode` follow/show/pause, `content?`, `zoom?` (état entier de l'écran salle, voir [modes](modes.md#écran-salle--suivi-automatique-et-pilotage-par-le-mj-cdc-écran-salle-lot-1)) ; state.updated (change.type screen.set) |
| effects.replay | MJ humain ; objet vide ; ack `{event_id}` et `fx.played` rejoué (`payload.replay: true`) |
| fog.update / notes.update | opération/version, champs fournis ; state.updated |
| walls.update / vision.explore | MJ ; murs de la carte (`walls` ou `source`) / mémoire d'exploration ; state.updated projeté par vision (voir [vision](vision.md)) |
| scene3d.prop | MJ ; état d'un élément mobile de la carte 3D (`element`, `state`) ; voir [cartes 3D](maps-3d.md) |
| terrain.update | MJ ; terrain difficile de la carte (`difficult_terrain`, liste complète) ; voir [vision](vision.md#terrain-difficile-mesure-des-distances-lot-4-md-15-md-16) |
| element.create/update/delete | mêmes données REST, element_id pour update/delete ; state.updated |
| action.submit/cancel | opération,text,character_ref / action_id ; action.queued/running/completed/failed/cancelled/uncertain |
| narration.publish | opération,text ; narration.published |
| consult.request | opération,kind,text ; consult.result privé MJ |
| media.publish | opération,asset_ref/job_ref,kind,visibility ; scene.ready/audio.ready/map.updated |
| zone.preview | placement_id,state,template?,arrows? ; zone.preview éphémère sans seq ni ack (voir [zones](zones.md)) |
| pointer.show / drawing.stroke | `{x, y}` / `{drawing_id, shape, points, visibility?}` ; pas la TV ; `pointer.shown` / `drawing.stroke` éphémères sans seq ni ack, chemin de zone.preview (voir [dessin](drawing.md)) |
| drawing.create / drawing.pin / drawing.delete | dessin fini, épinglé, retiré ; pas la TV ; ack `{dessin}` ; `drawing.created` / `drawing.pinned` / `drawing.deleted` sans seq, un dessin privé du MJ à son seul auteur ; `state.snapshot.drawings` (voir [dessin](drawing.md)) |
| drawing.show / drawing.clear | MJ seul : `{drawing_id}` montre au groupe un de ses dessins privés (`drawing.created` ou `drawing.pinned` à tous) / `{}` efface tous les dessins (`drawings.cleared`) ; ack (voir [dessin](drawing.md)) |
| loot.open / loot.claim / loot.coins / loot.ready / loot.resolve / loot.assign | écran du butin (CDC Butin, lot 1) ; pas la TV ; `loot.updated` éphémère sans seq, mêmes champs pour tous (voir [butin](loot.md)) |
| market.open / market.set / market.close / market.haggle / market.trade | étal du marchand (CDC Butin, lot 4) ; pas la TV ; `market.updated` éphémère sans seq, vue du MJ au MJ, vue filtrée aux joueurs et à la TV (voir [marchand](market.md)) |
| ambiance.audio | opération/version, ambiance?, track?, music?, locked?, tv?, source?, player? ; MJ (pupitre et source musicale : MJ humain, l'hôte), jamais la TV ; state.updated (change.type ambiance.audio) ; `ambiance.source {source, status}` public éphémère sans seq quand la source ou son état change, voir [ambiance](ambiance.md) |
| ambiance.sfx | operation_id, track (bruitage de la bibliothèque) ; MJ ; ambiance.sfx public éphémère sans seq, une fois par operation_id |
| `chat.send` avec `document_title` (MJ humain, message privé) | `notebook.document` (`entry_id`, `title`) au destinataire seulement, sans seq ni texte (voir [carnet](notebook.md)) |
| (REST) `POST /range-requests`, décision | `range_request.updated` (la demande d'exception de portée) au MJ et à son auteur seulement, sans seq ; `state.range_requests` dit si les demandes sont ouvertes (voir [mesures](measures.md)) |
| (REST) `POST /measures` | mesure des distances : `measure.shared` / `measure.cleared` publics éphémères sans seq, seulement pour une mesure partagée ; une mesure privée n'est diffusée à personne (voir [mesures](measures.md)) |
| voice.join / voice.leave | chat vocal (CDC Chat vocal, lot 0) : objet vide ; joueur ou MJ avec son compte, ou télé appairée (pas un service ni une vue publique sans télé) ; 8 écrans au plus (`voice_full`) ; `voice.joined` privé `{peer_id, ice_servers, peers}` (identifiants TURN éphémères, jamais le secret) puis ack ; `voice.peers` public éphémère sans seq à chaque entrée ou sortie (voir [chat vocal](voice-chat.md)) |
| voice.mute | chat vocal, lot 1 (CV-3) : `{peer_id, muted}` ; le MJ humain, entré dans le chat vocal, coupe ou rend le micro d'un **joueur** (`forbidden` pour tout autre écran ; `validation_error` pour la télé, un MJ ou un pair parti) ; ack `{}` ; annoncé par `voice.peers` (`muted` par pair), tenu par compte tant que la partie est ouverte (voir [chat vocal](voice-chat.md)) |
| voice.signal | `{to, kind: offer/answer/candidate, sdp? , candidate?}` d'un écran entré dans le chat vocal ; `voice.signal {from, kind, …}` au seul écran `to` de la même partie, jamais à un tiers ; sans seq, sans ack, jamais stocké ni journalisé ; destinataire inconnu ou d'une autre partie : remis à personne, sans erreur |
| voice.quality | `{state: ok/weak/lost}` (chat vocal, lot 4, CV-13) : l'écran dont la connexion est trop faible ou coupée l'annonce ; `ack {}` ; relayé à tous les écrans de la partie par `voice.peers` (`quality`), sans seq, jamais stocké ni journalisé |
| x_card.play | objet vide ; tout participant humain (pas la TV) ; `x_card.played` public, `payload` vide, enregistré sous `service/table`. Aucune ligne `ws.command` : l'auteur n'apparaît dans aucun journal (garde-fous GF-8 à GF-11, voir [garde-fous](table-safety.md)) |

Chaque commande est validée entièrement avant effet, même si type inconnu.
Les types hors catalogue renvoient bad_request, jamais une action par défaut.
Les événements `presence.updated` sont éphémères sans seq, contiennent seulement
les sujets/refs visibles actuellement connectés ; deux onglets = un sujet. `stand_in` y nomme le sujet qui tient
les boutons de l'hôte déconnecté, ou `null` (messages d'erreur guidés, lot 3, `docs/guided-messages.md`).
Une déconnexion retire la connexion, pas les participants persistants hub.
Les événements `health.status` (page santé, lot 3) sont éphémères sans seq :
`level` (`green`, `orange`, `red`, `unknown`), `message` `{fr, en}` et `notice`
(message manuel de l'admin `{text, ends_at}` ou `null`), relus du hub toutes les
30 s. Chaque connexion le reçoit en premier événement, avant `session.ready`,
puis toutes les parties le reçoivent quand il change. Hub injoignable :
`unknown`, jamais un faux vert.
L'événement `session.theme` (CDC Direction artistique par univers, lot 6) est éphémère, sans seq, envoyé à la seule
connexion qui entre, après `session.ready`, quand l'univers de la partie a un accent ou une police de titres : `accent`,
`accent_strong`, `accent_soft`, `on_accent` (couleurs `#rrggbb`, `#rrggbbaa` pour `accent_soft`, toutes ou aucune) et
`title_font` (une police de la liste du codex, servie par la table), chaque valeur `null` gardant la charte. La table le
lit au codex (`GET …/art-direction/theme`, jeton de service `codex:read`) et le garde 5 minutes ; le codex injoignable
ou l'univers sans fiche : pas d'événement, la charte. L'entrée n'attend jamais cette lecture. Rien d'autre de la fiche
« direction artistique » n'arrive à la table.

Les événements de tour IA sont encapsulés `agent.event` avec action_id,
turn_id, upstream_seq, event et data validés ; la visibilité calculée serveur
est filtrée à la livraison et au replay, y compris narration et médias différés.
Une consultation MJ ne rejoint jamais l'historique joueur ni un broadcast brut.

Effets visuels de combat (CDC Effets visuels, lot 2, [visual-effects.md](visual-effects.md)) : `fx.played` est
éphémère, sans `seq`, avec son propre `event_id` ; il suit `rules.resolved` de chaque action résolue. `payload.cues`
est le plan d'effets déjà filtré pour l'écran (joueurs, télé et vision) ; le MJ reçoit le plan complet. Une
résolution secrète du MJ n'en produit qu'un pour le MJ. Effets coupés par le MJ pour la séance (`state.effects.enabled`
faux, lot 5) : aucun `fx.played`. Un rejeu (`effects.replay`) renvoie le dernier avec un nouvel `event_id`.

Console de l'hôte (v1.2, [host-console.md](host-console.md)) : `console.suspended`, `console.resumed` et
`console.taken_over` sont publics, avec seulement `{suspended, controller}`. `console.relief*` et
`console.settings` sont réservés au MJ. Une commande WebSocket d'un MJ IA suspendu reçoit `error` avec le code
`ai_gm_suspended`.

Relève du fournisseur de la partie (CDC Fournisseurs d'IA en production, lot 4) : `ai.provider_relief` est public,
avec `{outcome: key|claude|human}` et, sauf `human`, `{member, mode, model, recipient}` ; ni montant ni raison.
`console.provider_relief` (raison, fournisseurs précédent et suivant, horodatage) est réservé au MJ.

MJ IA qui tarde (CDC Messages d'erreur guidés, lot 1) : `agent.provider.waiting` (un appel du fournisseur tarde) et
`agent.provider.retrying` (nouvel essai après un fournisseur muet) sont publics, avec `data` toujours vide. Les écrans en
tirent « Le narrateur reprend son souffle… » puis, passé le délai, le message clair et les boutons de l'hôte
([guided-messages.md](guided-messages.md)).

## Erreurs et fin de connexion

```json
{"v":1,"type":"error","request_id":"<uuid>","payload":{"error":{"code":"conflict","message":"State changed","details":[]},"request_id":"<uuid>"}}
```

Code commun stable, détails sans corps brut/secret. Erreur de commande non
fatale laisse la socket ouverte ; aucune mutation partielle. Auth invalide
avant handshake => refus401/403 ; après accept =>1008 puis réauthentification.
Message invalide/non JSON/binaire =>bad_request puis1003 pour binaire,
version inconnue=>1002 ; trop gros=>1009 ; surcharge/lecteur lent=>1013.
Erreur interne=>1011 avec message générique. Hub indisponible pendant contrôle
courant : service_unavailable puis1013, pas de diffusion privée. Fermeture
session hub=>1008, expiration JWT=>1008, fermeture normale client=>1000.

Ping client toutes20s ; contrôle membership/contexte et expiration au plus30s,
même sans message. Onglet caché (YVE-539) : le MJ et la télé gardent leur WebSocket,
leurs pings et leur présence (sinon l'hôte était annoncé parti et la télé ne suivait
plus le MJ) ; un joueur la garde `HIDDEN_GRACE_MS` (2 min), puis la ferme pour
économiser la batterie, sans départ annoncé avant. Ce délai est côté client : une page
gelée par le système (téléphone verrouillé dont la socket est fermée) est encore
annoncée partie dès la fermeture ; un délai côté serveur serait un autre lot. Au retour sur l'onglet ou après une
reconnexion, l'écran relit contexte, groupe, médias et listes (`table-resync`). Reconnexion sur panne transitoire avec backoff1/2/4/8/16/30s
et jitter ; 1008 impose passage SSO. Rafraîchir JWT uniquement côté serveur.
Message <=64Kio,10 commandes/s burst20 par sujet, file sortie100 ; commandes
refusées avant effet si capacité indisponible. Ne jamais journaliser trames,
headers, cookies ni URL query. Chaque commande dispose d'un request_id corrélé.

Livraison06 : combat.start (operation_id, expected_version, token_ids),
combat.next et combat.end (operation_id, expected_version) sont des commandes
versionnées MJ ; réponse state.updated projetée puis ack. token.move accepte
le flag strict override_speed (MJ uniquement). Voir [combat](combat.md) pour les
initiatives, budgets, reçus et données masquées lorsque l'actif est secret.

Pont MJ IA implémenté, statuts et réconciliation : [agents.md](agents.md).

## Claude comme MJ IA (YVE-71)

- `console.driver` (public) : `{suspended, controller, driver, operator}`, le MJ IA qui mène.
- `ai.status` (public, non persisté) : `{thinking, unresponsive}`, pour « Le MJ réfléchit… » et « Le MJ ne répond plus ».
- `narration.retracted` (public) : `{event_id}`. L'hôte a retiré une narration du MJ IA ; les écrans la masquent et ne la
  lisent plus. Au rejeu, la narration d'origine porte `payload.retracted: true`.
- `ai.alert`, `ai.tool`, `ai.summary` (réservés au MJ) : alerte de silence, lecture de Claude, résumé de session.

Voir [claude-gm.md](claude-gm.md).
