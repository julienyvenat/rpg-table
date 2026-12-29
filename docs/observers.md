# Rôle observateur (lot 1 : vue de la télé, aucune action ; lot 2 : chat des observateurs)

CDC « JDR 4.0 - CDC Rôle observateur » v1.0 (OB-1, OB-2, OB-11, §7). Le hub tient les observateurs et leur admission
(contrat `rpg-hub/docs/observers.md`, lot 0) ; la table les admet en lisant ce contrat, rien d'autre ne change.

## Admission

- Un compte du hub dont le jeton ne porte pas la campagne de la séance (`campaigns[campaign]` absent) est un candidat
  observateur. `Hub.authorize` appelle alors `GET /api/v1/sessions/{id}/observer?subject=<sub>` avec le jeton machine de
  la table, à **chaque** autorisation (REST, WebSocket à chaque commande et à chaque livraison). Le sujet vient toujours
  de la session navigateur ou du jeton vérifié, jamais du client.
- 200 (réponse vérifiée : `role: "observer"`, même sujet, même séance, même campagne, `admitted_at` lisible) → contexte
  `role: "player"`, `observer: true`. 404 → refus (socket fermée en 1008). Toute autre réponse → 503.
- Le contrôle du hub vaut pour toute la campagne : une séance **close** (le passé) répond 404 à l'observateur.
  L'admission se faisant au début d'une séance, tout ce qu'une séance en cours ou à venir contient date de sa présence.
- Il ne lit que par son navigateur (cookie de session de la table) : avec son jeton en Bearer (API, MCP rejoué en REST)
  ou en WebSocket Bearer, aucune route d'observateur ne s'ouvre (403).
- Retiré ou refusé par le hub : la lecture suivante répond 404 ; sa WebSocket se ferme au plus tard au ping suivant
  (25 s) ou au prochain événement livré.
- Un observateur n'a ni présence ni place : sa WebSocket s'ouvre sans présence autorisée. Un membre (MJ, joueur) sans
  présence est toujours refusé (`presence_authorization_required`), comme avant.

## Ce qu'il voit (OB-1)

Exactement la télé : vue `tv` forcée quoi que demande le client, audience publique sans sujet, vision du groupe
(`public_screen` dans `rpg_table/hub.py`, utilisé par `Peer.seer`, `viewer` et la création du pair). Jets du MJ réduits
à « le MJ lance les dés », ni message privé, ni carnet, ni notes du MJ, ni limites. Il n'est compté nulle part comme
présent (`presence.updated`) et ne devient jamais le remplaçant de l'hôte.

**Rien d'antérieur à son admission (OB-11)** : à la reprise WebSocket, les événements (chat, jets, journal, état) créés
avant `admitted_at` ne sont pas rejoués ; les jets cachés clos avant l'admission sont retirés (une demande encore
ouverte reste, comme sur la télé). Des médias publiés avant l'admission, seule la dernière publication de chaque sorte
de scène et d'ambiance (ce que la télé montre encore) est listée et lisible ; ni voix ni document d'avant. L'instantané de l'état courant est celui de la
télé, document montré à l'écran par le MJ compris (ES-8).

Le navigateur de l'observateur ouvre le lien de la partie (`table_url` du hub) ; `browser-context` répond
`observer: true` et `presence_ready: true`, et l'écran le mène sur `/sessions/{id}/tv`, avec le bandeau « Vous
observez la partie » / « You are watching this game ». Avant le début de la séance : un simple écran d'attente, jamais le
ralliement de la télé (lien du salon, joueurs connectés).

## Ce qu'il fait (OB-2) : rien, par liste blanche

- **REST** : seulement `GET` (ou `HEAD`) des lectures de la télé (`OBSERVER_READS`) : `browser-context`,
  `conditions/catalog`, `rules/module`, `zones/catalog`, `travel`, `scenes/files/…`, `assets/{id}/file`, et avec `view=tv` obligatoire :
  `party`, `media`, `media/{id}/file`, `hidden-rolls`, `zones`, `measures`, `scenes/stage`, `world-map`,
  `world-map/{carte}/image`, `voice/{événement}[/{n}]`, `npc/{événement}/audio|portrait`, `ambiance/source`,
  `ambiance/library`, `ambiance/tracks/{piste}`. Toute autre route, toute écriture → 403.
- **WebSocket** : `resume`, `ping`, `timing` seulement (`OBSERVER_COMMANDS`) ; toute autre commande (chat, jet, dessin,
  pointeur, mesure, carte X, jets cachés, chat vocal, jetons, butin, marché…) → erreur `forbidden`, socket ouverte.
- **MCP** : refusé (403), comme toute requête Bearer d'un observateur.

Décision (OB-1 contre OB-11) : la carte du monde (lieux entendus ou visités) et le trajet du groupe sont montrés comme sur
la télé ; ils font partie de l'état affiché, pas de l'historique de la partie (chat, journal, jets).

Une route ajoutée plus tard est donc fermée à l'observateur tant qu'elle n'est pas inscrite dans `OBSERVER_READS`.

Seule exception (lot 2) : le chat des observateurs, ci-dessous. `chat.send`, le chat de la table, les messages privés et
« Corriger » restent fermés : l'observateur ne parle jamais à la table.

## Le chat des observateurs (lot 2, OB-8, OB-9, §9)

Un canal à part, **pas** un message de la table : ses lignes sont dans leur propre table (`ObserverMessage`,
`rpg_table/observer_chat.py`), hors de `ChatEvent`. Aucun chemin qui lit le chat (événements, historiques `GET /chat`,
messages privés, journal du hub, résumé de fin de séance, console de l'hôte, MJ IA) ne peut donc le renvoyer. Une ligne :
auteur (`actor_sub`, jamais le client), séance, texte, date ; elle prend un `seq` de la séance, comme tout événement
(une lacune dans la suite des `seq` d'un joueur ne dit que « il s'est passé quelque chose », comme un jet du MJ ; limite
assumée, jamais le contenu).

| | pendant la séance | séance terminée (`ended`) |
|---|---|---|
| Observateur admis | écrit et lit | lit (ne peut plus écrire : 409 `session_ended`) |
| MJ (pas de souffleur), joueur | rien : 403 `observer_chat_closed`, aucun événement WebSocket | lit, en lecture seule |
| Télé, jeton de service, MJ IA | rien | rien |

- `POST /api/v1/sessions/{id}/observer-chat` `{operation_id, text}` (1 à 2000 caractères, ni destinataire ni canal) : un
  observateur admis, par son navigateur seulement (Bearer et MCP : 403). Rejouer la même opération renvoie la même
  ligne ; le même identifiant avec un autre texte : 409. Réponse `{operation_id, event_id, seq}`.
- `GET /api/v1/sessions/{id}/observer-chat?limit=&before_seq=` : `{items, next_before_seq, readable}` ; `readable` dit que
  la séance est terminée. Un observateur ne reçoit rien d'antérieur à son admission (OB-11). Les membres qui le relisent
  ne reçoivent ni `actor_sub` ni aucun autre identifiant d'observateur (« Un observateur »).
- WebSocket : commande `observer_chat.send` (même corps), seule commande d'écriture d'un observateur ; refusée à tout
  autre (`forbidden`). Événement `observer_chat.message`, envoyé aux seuls pairs observateurs (filtre à la diffusion et
  à la livraison) et rejoué à la reprise ; `project_event` le refuse pour tout autre public.
- `browser-context.observer_chat_readable` : vrai aux membres quand la séance est terminée **et** que des observateurs ont
  écrit ; il montre le bouton « Lire le chat des observateurs » du récapitulatif (joueur : onglet récit ; MJ : sous
  « Précédemment dans la campagne »). Rien n'est lu avant l'ouverture du bouton.

Tests : `tests/test_observer_chat.py` (vrai hub), `tests/test_observer_chat_browser.py` (navigateur, FR et EN).

Tests : `tests/test_observer.py` (vrai hub), `tests/test_observer_browser.py` (navigateur).
