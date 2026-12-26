# Chat vocal (CDC Chat vocal, lots 0 à 4)

Les joueurs à distance parlent et entendent la table en direct (CV-1) ; la télé du salon, micro et son, compte comme un
participant (CV-2). Le son passe directement d'un navigateur à l'autre en WebRTC, sans rien installer, avec un relais
TURN hébergé sur l'infrastructure de Julien pour les connexions difficiles (CV-11). Code : `rpg_table/voice_chat.py`
(signalisation, identifiants TURN), `frontend/src/voice/voiceChat.ts` (connexions), `components/VoiceChat.tsx` (bouton).

## Principes

- **Rien n'est enregistré.** La table ne reçoit jamais de son : elle ne fait que passer la signalisation (offres,
  réponses, candidats ICE). Ces trames ne sont ni stockées (aucun `seq`, aucun journal hub), ni journalisées (pas de
  ligne `ws.command` pour `voice.signal`, jamais de SDP ni d'adresse dans les journaux).
- **Chiffrement du navigateur.** Le son est chiffré de bout en bout par DTLS-SRTP ; le relais TURN ne voit que des
  paquets chiffrés.
- **Maillage, 8 participants au plus** par partie, la télé du salon comptée pour un : chaque écran ouvre une connexion
  vers chacun des autres. Le neuvième reçoit `voice_full`.
- **Jamais de blocage.** Micro refusé ou absent : l'écran rejoint quand même et écoute la table (« Micro refusé : vous
  entendez la table, la partie continue à l'écrit »). Chat vocal plein ou en panne : la partie continue à l'écrit.

## Qui peut joindre qui

| Écran | `voice.join` |
|---|---|
| Joueur participant de la partie, avec son compte | oui (`kind: player`) |
| MJ humain de la partie, avec son compte | oui (`kind: gm`) |
| Télé appairée du salon (P-5) | oui (`kind: tv`, sans sujet) |
| Vue publique ouverte avec un compte sans télé appairée (spectateur) | non, `forbidden` |
| Service (MJ IA, client MCP) | non, `forbidden` |
| Joueur hors de la partie, ou d'une autre partie | n'entre pas dans la salle WebSocket de cette partie |

Une trame `voice.signal` ne part que d'un écran entré dans le chat vocal (`forbidden` sinon) et ne va qu'à l'écran
désigné par `to`, s'il est dans le chat vocal **de la même partie**. Un identifiant inconnu, parti ou d'une autre partie :
la trame n'est remise à personne, sans erreur (rien n'indique l'existence d'un pair). Les droits sont revérifiés auprès du
hub comme pour les autres trames en direct (au plus toutes les 2 s, `PREVIEW_RECHECK`).

## Trames (WebSocket `rpg-table.v1`)

Commandes :

- `voice.join` `{}` : entrer dans le chat vocal. Réponse privée `voice.joined`, puis `ack {peer_id}`. Rejouer
  `voice.join` en étant déjà entré redonne `voice.joined` avec le même `peer_id` et de nouveaux identifiants TURN.
- `voice.leave` `{}` : sortir ; `ack {}`. Fermer la WebSocket fait sortir aussi.
- `voice.quality` `{state}` (lot 4) : `state` vaut `ok`, `weak` ou `lost`. L'écran dit que sa connexion est trop faible
  (`weak`) ou coupée (`lost`) ; `ack {}`. Refusé (`forbidden`) hors du chat vocal ; tout autre champ ou état est une
  `validation_error`. L'état n'est ni stocké ni journalisé et repart à `ok` quand l'écran quitte puis rejoint.
- `voice.mute` `{peer_id, muted}` (lot 1, CV-3) : le **MJ humain**, entré dans le chat vocal, coupe (`muted: true`) ou rend
  (`false`) le micro d'un **joueur**. `forbidden` pour tout autre écran (joueur, télé, service) : un joueur ne coupe
  personne, pas même lui-même ; `validation_error` pour la télé, un MJ ou un pair parti. Ack `{}`. La coupure est tenue
  **par compte** tant que la partie est ouverte : quitter puis rejoindre, ou recharger la page, ne la lève pas. Le son
  passe de navigateur à navigateur : la table ne peut que l'annoncer, et chaque écran la fait respecter (voir Réglages).
- `voice.signal` `{to, kind, sdp?, candidate?}` : `to` est le `peer_id` du destinataire ; `kind` vaut `offer` ou
  `answer` (avec `sdp`, 30 000 caractères au plus) ou `candidate` (avec `candidate {candidate, sdpMid?,
  sdpMLineIndex?, usernameFragment?}`, la forme de `RTCIceCandidate.toJSON()`). Aucun ack ; une trame mal formée reçoit `validation_error`. Seau de débit propre (rafale 240,
  60 par seconde) : la rafale de candidats ICE à l'entrée ne touche pas le chat ni les déplacements ; au-delà, la
  trame est perdue sans erreur ni fermeture de la WebSocket (la partie continue).

Événements, tous éphémères (sans `seq`, jamais rejoués) :

- `voice.joined` (à l'écran qui entre seulement) : `{peer_id, ice_servers, peers}`.
- `voice.peers` (à tous les écrans de la partie) : `{peers: [{peer_id, kind, subject, quality, muted}]}`, `subject` nul pour la
  télé, `quality` valant `ok`, `weak` ou `lost`, `muted` vrai quand le MJ a coupé ce joueur (`false` pour la télé et le MJ). Envoyé à chaque entrée, sortie ou changement d'état (CV-13). Le `peer_id` est tiré au hasard à chaque entrée ; il ne dit rien du compte.
- `voice.signal` (au seul destinataire) : `{from, kind, sdp | candidate}`.

Négociation côté navigateur : à chaque `voice.peers`, l'écran dont le `peer_id` est le plus petit (ordre des chaînes)
envoie l'offre ; l'autre répond. Deux offres ne se croisent donc jamais. Le micro est rendu au navigateur (voyant éteint) en quittant, et dès que le chat vocal est plein ou en panne ; la télé
ne montre le bouton que si elle est appairée. Une reprise de la WebSocket (`session.ready`)
fait rentrer l'écran de nouveau, avec un nouveau `peer_id` ; les autres ferment l'ancienne connexion à la liste suivante.

## Réglages (lot 1)

Tout se passe sur l'appareil, dans un dock flottant (micro, « appuyer pour parler », réglages) et un panneau de
personnes. Rien n'est enregistré côté serveur : seuls les volumes et le mode « appuyer pour parler » restent dans le
navigateur (`localStorage` : `rpg-table.voice.volumes`, `rpg-table.voice.push-to-talk`).

- **Couper son micro (CV-3).** Un bouton coupe ou rend le micro. Coupé, la piste n'est plus envoyée à aucun pair
  (`replaceTrack(null)` : aucun paquet ne part, ce n'est pas du silence transmis) ; le micro reste ouvert pour le
  voyant du navigateur tant qu'on est dans le chat vocal.
- **Le MJ coupe un joueur (CV-3).** Par `voice.mute`. Le joueur coupé voit « Le MJ a coupé votre micro », son bouton est
  désactivé, la touche et « appuyer pour parler » n'ouvrent rien ; chaque autre écran coupe en plus ce flux chez lui
  (`audio.muted`) et le marque « micro coupé par le MJ ». Le MJ rend la parole d'un geste.
- **Volume par personne (CV-4).** Un curseur par personne (0–100 %), qui ne règle que le flux de cette personne sur cet
  appareil ; clé : le compte (`tv` pour la télé), pas l'identifiant de pair tiré à chaque entrée.
- **Appuyer pour parler (CV-6).** Case « Appuyer pour parler » : la piste ne part que tant que la touche **V** ou le
  bouton « Maintenir pour parler » est tenu (clavier ; tactile à 390 px, cible de 44 px au moins). La touche est
  ignorée dans un champ de saisie et relâchée si la page perd le focus.
- **Indicateur de parole (CV-7).** Détection de niveau (`AnalyserNode`, niveau efficace > 0,02, maintien 400 ms) sur
  chaque flux reçu et sur son propre micro quand il envoie ; un point s'allume à côté du nom (et la bordure du dock).
  Une personne coupée n'est jamais « en train de parler ». Le contenu du son n'est pas lu.
- **Baisse de la musique (CV-5).** Tant que quelqu'un parle, l'appareil appelle `mixer.voiceStart()` (puis `voiceEnd()`),
  le même ducking que PA-7 (`DUCK_GAIN`, voir [ambiance](ambiance.md)) ; la musique remonte après un court maintien.

## Échanges privés à la voix (lot 2, CV-8, CV-9)

Le joueur maintient « 🔒 Parler au MJ » : seul le MJ l'entend. Le MJ maintient le nom d'un joueur : seul ce joueur
l'entend. Relâcher (où que soit le pointeur) ou quitter la fenêtre rétablit le canal public ; rien d'autre ne le rétablit : si
l'interlocuteur part ou si la connexion reprend pendant l'échange, la piste publique reste coupée jusqu'au relâchement. Souris, doigt (390 px) ou clavier
(Espace, Entrée). Le bouton n'apparaît que micro ouvert, jamais sur la télé ; sans MJ dans le chat vocal, il est grisé.

- **Canal séparé** (risque §11 « échange privé entendu par erreur ») : chaque connexion joueur ↔ MJ, et seulement elle
  (ni entre joueurs, ni avec la télé), négocie dès l'entrée une seconde piste audio, privée, portée par une copie du
  micro, muette hors échange. Le navigateur lit la seconde piste reçue dans un lecteur à part et l'ignore sur une
  connexion qui n'est pas joueur ↔ MJ.
- **Piste publique coupée, pas baissée** : pendant l'échange, la piste publique vers tous (MJ compris) n'envoie que du
  silence ; seule la piste privée de l'interlocuteur porte le micro. Les autres écrans continuent de recevoir des paquets
  (silencieux), comme d'un joueur qui se tait.
- **Rien ne passe par la table** : ouvrir ou fermer la piste privée ne renégocie rien et n'envoie aucune trame (ni
  `voice.signal`, ni indicateur) ; les autres écrans et la télé ne peuvent pas savoir qu'un échange a lieu. Un indicateur
  de parole (lot 1) se calcule sur la seule piste publique reçue, jamais sur la piste privée ni à partir du micro local
  diffusé à la table.
- **MJ IA** (`gm_type: ai`) : le même geste coupe la piste publique et enregistre l'extrait sur l'appareil, en mémoire
  (le dernier seulement). Au relâchement, il est retranscrit pour le MJ IA (lot 3, ci-dessous).

## Retranscription pour le MJ IA (lot 3, CV-10, CV-12)

Avec un MJ IA, ce que le joueur dit en maintenant « 🔒 Parler au MJ » devient **son message privé écrit au MJ** (COM-2),
marqué « dit à la voix ». Code : `rpg_table/voice_transcription.py`, `components/VoiceChat.tsx` (`useSpokenClip`).

`POST /api/v1/sessions/{id}/voice/transcriptions` `{operation_id, lang?, audio}` : `audio` est l'extrait en base64
(WebM/Opus, Ogg, MP4/AAC ou WAV, 2 Mio au plus), `lang` `fr` (défaut) ou `en`.

- **Qui** : un joueur de la partie, avec son compte, quand la campagne a un MJ IA. MJ, hôte, télé, service et partie à
  MJ humain : `forbidden` (avec un MJ humain, l'échange privé reste à la voix, lot 2).
- **Chemin** : la table relaie l'extrait à rpg-media (`POST /api/v1/transcriptions`, identité de service
  `media:generate`, voir `rpg-media/docs/transcription.md`) avec les **noms que ce joueur connaît** : noms des
  personnages de la partie et titres des entrées PNJ et lieux de son carnet (sa projection, jamais la vue MJ), 100 au
  plus, son carnet en dernier. Une source de noms lente (1,5 s) ou en panne en donne moins, sans refuser.
- **Résultat** : le texte (espaces normalisés, 2 000 caractères au plus) est enregistré comme `chat.message` privé
  `{to: "gm", spoken: true}` de ce joueur, avec les mêmes règles qu'un message privé écrit : diffusé à son auteur et aux
  MJ seulement, jamais aux autres joueurs ni à la télé, au journal du hub en visibilité MJ. Le MJ IA le lit avec
  `list_private_messages` comme une réponse écrite. Réponse `{operation_id, event_id, seq, text}`. Rejouer la même
  `operation_id` rend le même message sans nouvelle transcription.
- **Rien n'est conservé (CV-12)** : l'extrait ne vit qu'en mémoire le temps de l'appel (ni disque, ni base, ni journal,
  ni trace) ; rpg-media fait de même. Le navigateur l'envoie une seule fois puis l'oublie (`takeClip`).
- **En panne** : `503 transcription_unavailable` (rpg-media absent, saturé, en panne, quota), `422
  transcription_rejected` (extrait trop long, trop lourd ou illisible), `422 transcription_empty` (rien d'entendu). Le
  navigateur affiche le message guidé `voice_transcription_unavailable` (FR et EN) et ouvre le récit avec la saisie
  **privée au MJ** au premier plan : le joueur écrit. La partie ne dépend jamais de la transcription.
- Débit : le seau du chat (20, puis 10 par seconde) ; rpg-media limite à 20 phrases par minute et par joueur.

## Identifiants TURN

Le relais est le service `rpg-turn` (coturn) de rpg-platform, configuré en `use-auth-secret` avec un secret partagé. La
table le reçoit dans `TABLE_TURN_SECRET` (jamais affiché, absent de la représentation des réglages) et ne l'envoie
jamais : `voice.joined.ice_servers` contient

```json
[{"urls": ["turn:turn.example:3478?transport=udp", "turn:turn.example:3478?transport=tcp"],
  "username": "<expiration unix>:<peer_id>", "credential": "<base64 HMAC-SHA1(secret, username)>"}]
```

- `TABLE_TURN_URLS` : URL `turn:` séparées par des virgules (`hôte[:port][?transport=udp|tcp]`) ; pas de `turns:`,
  le relais tourne sans TLS (le son est déjà chiffré DTLS-SRTP, TCP couvre les réseaux qui bloquent l'UDP).
- `TABLE_TURN_SECRET` : secret partagé avec coturn (32 caractères au moins), obligatoire avec les URL ; seul, il ne
  fait rien.
- `TABLE_TURN_TTL_S` : durée de validité, 8 h par défaut (600 à 86 400 s). Passé ce délai, coturn refuse de prolonger
  l'allocation ; une reprise de la WebSocket redonne des identifiants neufs.

Sans `TABLE_TURN_URLS`, `ice_servers` est vide : connexions directes seulement (même réseau, développement).

Limite connue : une connexion qui passe encore par le relais au bout de la durée des identifiants (8 h) se coupe ; le
repli à l'écrit ci-dessous la rattrape, la reconnexion manuelle donne des identifiants neufs.

## Connexion trop faible : repli à l'écrit (lot 4, CV-13)

Le navigateur mesure lui-même sa connexion (`frontend/src/voice/quality.ts`, `VoiceChat.measure`) : une mesure toutes les
2 s, par connexion, avec `getStats` (paquets reçus et perdus, gigue, aller-retour de la paire ICE retenue) et l'état de la
connexion ICE. Rien n'est envoyé à la table que le verdict.

| Verdict | Condition |
|---|---|
| `weak` | **toutes** les connexions qui portent du son sont mauvaises **3 mesures de suite** (6 s) : perte ≥ 15 % des paquets depuis la mesure précédente (10 paquets au moins, ou plus aucun paquet reçu alors qu'il en venait), gigue ≥ 100 ms, ou aller-retour ≥ 800 ms |
| `lost` | toutes les connexions sont coupées : ICE `failed` (tout de suite), ou `disconnected` depuis 5 s sans retour |
| `ok` | le reste ; une mesure bonne remet le compte à zéro (hystérésis : une mauvaise mesure isolée, une coupure de moins de 5 s ne changent rien) |

Une seule connexion mauvaise parmi d'autres ne suffit pas : c'est le pair qui est en difficulté, et c'est à lui de se
couper. Les seuils sont des constantes (`THRESHOLDS`), pas des réglages.

Au verdict `weak` ou `lost`, l'écran : ferme toutes ses connexions audio, rend le micro (voyant éteint), envoie
`voice.quality`, affiche un **message guidé** (cas `voice_weak` ou `voice_lost`, FR et EN, registre clair), met la
**saisie écrite au premier plan** (premier champ `data-written-input` visible : l'action du joueur ou le message de
la table) et propose **Reconnecter le chat vocal**. Il reste dans le chat vocal pour que les autres le sachent : tous
les écrans reçoivent `voice.peers` avec son `quality`, ferment leur connexion vers lui, n'en ouvrent plus, et affichent
« *Nom* : connexion trop faible, suit à l'écrit » (le nom du personnage s'il est connu, « Un participant » sinon) ; la
télé du salon le montre aussi. Le reste du chat vocal continue. La reconnexion manuelle quitte puis rejoint (micro
redemandé, nouveau `peer_id`, état `ok`) ; il n'y a pas de reprise automatique du son, pour ne pas alterner entre
voix et écrit sur une connexion instable. La partie ne dépend jamais du chat vocal : aucune action, aucun tour n'attend
le son.

## Tests

- `tests/test_voice_chat.py` (vrai hub) : une trame n'arrive qu'à son destinataire (ni au MJ, ni à la télé, ni à
  l’autre joueur), spectateur refusé, écran d'une autre partie sans effet, trames mal formées refusées,
  limite de 8, départ et déconnexion, identifiants TURN signés et expirants sans le secret, rien dans les événements ni
  dans les journaux.
- `tests/test_voice_private_browser.py` (Chromium, MJ, deux joueurs et télé) : joueur → MJ à la souris et MJ → joueur
  au clavier ; l'interlocuteur entend sur la piste privée, la piste publique est silencieuse chez tous, les autres
  joueurs et la télé n'ont aucune piste privée de cet échange et **aucune trame** ne part ni n'arrive pendant
  l'échange ; relâcher rétablit le canal public ; MJ IA, extrait enregistré sur l'appareil sans aucune trame du chat vocal.
- `tests/test_voice_transcription.py` (vrai hub) : « je fouille discrètement la poche du garde » dit au MJ IA → message
  privé `spoken` lu par le MJ IA sur le MCP, reçu par son auteur, jamais par l'autre joueur ni la télé (WebSocket et
  historique) ; renvoi idempotent ; aucun octet de l'extrait dans les fichiers de la table ni dans les journaux ;
  refus par rôle et MJ humain ; transcription en panne ou vide, le message écrit passe ; noms connus et contrat avec
  rpg-media (sans hub, en CI).
- `tests/test_voice_private_browser.py` (lot 3) : l'extrait part une fois au relâchement, en REST et sans trame du chat
  vocal ; en panne, message guidé et saisie privée au MJ au premier plan.
- `tests/test_voice_chat_browser.py` (Chromium, faux micro `--use-fake-device-for-media-stream`) : deux joueurs à
  distance et la télé s'entendent (paquets et énergie audio reçus sur chaque connexion, délai réseau et tampon sous
  300 ms), micro rendu en quittant ; micro refusé, l'écran entend la table sans rien envoyer ; chat vocal plein, message
  clair et micro rendu ; la partie reste en direct dans tous les cas.

- `tests/test_voice_chat.py::test_a_weak_connection_*` : `voice.quality` diffusé à tous les écrans (joueurs, MJ, télé),
  refusé hors du chat vocal et au spectateur, validé, remis à `ok` en rejoignant, rien d'enregistré.
- `tests/test_voice_chat_browser.py` (lot 4) : statistiques simulées (perte, aller-retour) et ICE coupé (`disconnected`
  qui dure, `failed`) : audio coupé, message guidé FR et EN, saisie au premier plan et utilisable, autres écrans
  informés, reconnexion manuelle ; une mauvaise mesure isolée ou une coupure brève ne coupent rien.

- `tests/test_voice_chat.py::test_only_the_gm_mutes_a_player_…` : le MJ coupe un joueur, tout autre écran (joueur, télé)
  est refusé, la coupure survit à un retour, rien n'est enregistré.
- `tests/test_voice_chat_browser.py` (lot 1) : micro coupé → aucune piste ni paquet ; appuyer pour parler au clavier et
  au doigt à 390 px ; indicateur de parole et volume par personne enregistré localement ; la musique baisse puis remonte ;
  le MJ coupe un joueur, qui le voit et ne peut pas rouvrir son micro.

Lot suivant du CDC : recette (lot 5).
