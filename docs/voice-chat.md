# Chat vocal (CDC Chat vocal, lots 0 et 2)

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
- `voice.signal` `{to, kind, sdp?, candidate?}` : `to` est le `peer_id` du destinataire ; `kind` vaut `offer` ou
  `answer` (avec `sdp`, 30 000 caractères au plus) ou `candidate` (avec `candidate {candidate, sdpMid?,
  sdpMLineIndex?}`). Aucun ack ; une trame mal formée reçoit `validation_error`. Seau de débit propre (rafale 240,
  60 par seconde) : la rafale de candidats ICE à l'entrée ne touche pas le chat ni les déplacements ; au-delà, la
  trame est perdue sans erreur ni fermeture de la WebSocket (la partie continue).

Événements, tous éphémères (sans `seq`, jamais rejoués) :

- `voice.joined` (à l'écran qui entre seulement) : `{peer_id, ice_servers, peers}`.
- `voice.peers` (à tous les écrans de la partie) : `{peers: [{peer_id, kind, subject}]}`, `subject` nul pour la télé.
  Envoyé à chaque entrée ou sortie. Le `peer_id` est tiré au hasard à chaque entrée ; il ne dit rien du compte.
- `voice.signal` (au seul destinataire) : `{from, kind, sdp | candidate}`.

Négociation côté navigateur : à chaque `voice.peers`, l'écran dont le `peer_id` est le plus petit (ordre des chaînes)
envoie l'offre ; l'autre répond. Deux offres ne se croisent donc jamais. Le micro est rendu au navigateur (voyant éteint) en quittant, et dès que le chat vocal est plein ou en panne ; la télé
ne montre le bouton que si elle est appairée. Une reprise de la WebSocket (`session.ready`)
fait rentrer l'écran de nouveau, avec un nouveau `peer_id` ; les autres ferment l'ancienne connexion à la liste suivante.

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
  (le dernier seulement) ; rien n'est envoyé ni conservé ailleurs. Sa retranscription pour le MJ IA est le lot 3.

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

Limites connues du lot 0 : une connexion qui passe encore par le relais au bout de la durée des identifiants (8 h) se
coupe sans reprise automatique, et une connexion en échec (`failed`) n'est pas relancée : quitter puis rejoindre le chat
vocal (ou recharger la page) la rétablit. Le repli propre à l'écrit sur connexion faible est le lot 4.

## Tests

- `tests/test_voice_chat.py` (vrai hub) : une trame n'arrive qu'à son destinataire (ni au MJ, ni à la télé, ni à
  l’autre joueur), spectateur refusé, écran d'une autre partie sans effet, trames mal formées refusées,
  limite de 8, départ et déconnexion, identifiants TURN signés et expirants sans le secret, rien dans les événements ni
  dans les journaux.
- `tests/test_voice_private_browser.py` (Chromium, MJ, deux joueurs et télé) : joueur → MJ à la souris et MJ → joueur
  au clavier ; l'interlocuteur entend sur la piste privée, la piste publique est silencieuse chez tous, les autres
  joueurs et la télé n'ont aucune piste privée de cet échange et **aucune trame** ne part ni n'arrive pendant
  l'échange ; relâcher rétablit le canal public ; MJ IA, extrait gardé sur l'appareil sans rien envoyer.
- `tests/test_voice_chat_browser.py` (Chromium, faux micro `--use-fake-device-for-media-stream`) : deux joueurs à
  distance et la télé s'entendent (paquets et énergie audio reçus sur chaque connexion, délai réseau et tampon sous
  300 ms), micro rendu en quittant ; micro refusé, l'écran entend la table sans rien envoyer ; chat vocal plein, message
  clair et micro rendu ; la partie reste en direct dans tous les cas.

Lots suivants du CDC : réglages, indicateur de parole et baisse de la musique (lot 1), retranscription pour le MJ IA (lot 3), repli à l'écrit sur connexion faible (lot 4), recette (lot 5).
