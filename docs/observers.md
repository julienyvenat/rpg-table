# Rôle observateur (lot 1 : vue de la télé, aucune action)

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
  `conditions/catalog`, `zones/catalog`, `travel`, `scenes/files/…`, `assets/{id}/file`, et avec `view=tv` obligatoire :
  `party`, `media`, `media/{id}/file`, `hidden-rolls`, `zones`, `measures`, `scenes/stage`, `world-map`,
  `world-map/{carte}/image`, `voice/{événement}[/{n}]`, `npc/{événement}/audio|portrait`, `ambiance/source`,
  `ambiance/library`, `ambiance/tracks/{piste}`. Toute autre route, toute écriture → 403.
- **WebSocket** : `resume`, `ping`, `timing` seulement (`OBSERVER_COMMANDS`) ; toute autre commande (chat, jet, dessin,
  pointeur, mesure, carte X, jets cachés, chat vocal, jetons, butin, marché…) → erreur `forbidden`, socket ouverte.
- **MCP** : refusé (403), comme toute requête Bearer d'un observateur.

Décision (OB-1 contre OB-11) : la carte du monde (lieux entendus ou visités) et le trajet du groupe sont montrés comme sur
la télé ; ils font partie de l'état affiché, pas de l'historique de la partie (chat, journal, jets).

Une route ajoutée plus tard est donc fermée à l'observateur tant qu'elle n'est pas inscrite dans `OBSERVER_READS`.

Tests : `tests/test_observer.py` (vrai hub), `tests/test_observer_browser.py` (navigateur).
