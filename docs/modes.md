# Modes de jeu et écrans — lot 1

La table affiche un seul mode à la fois : **narration** (bleu), **exploration**
(vert) ou **combat** (orange). Le violet est réservé au privé (messages privés,
éléments cachés côté MJ). Seul le MJ change de mode : le MJ humain par les boutons
de sa tablette, le MJ IA par l'outil MCP `set_mode`. Le mode est un champ de l'état
serveur (`state.mode`), versionné comme la carte ; chaque changement produit un
`state.updated` (avec `change: {type: "mode.set", mode, previous}`) diffusé en
temps réel. TV et téléphones basculent dès sa réception, et une reconnexion reprend
dans le mode courant.

Le mode n'est pas la phase mécanique : `phase`/`combat` (initiative, budgets) gardent
leurs commandes `combat.*`. Le MJ passe en mode combat puis lance l'initiative.

## Écrans

| URL | Écran | Projection |
|---|---|---|
| `/sessions/{uuid}` | Téléphone joueur (390 px d'abord) ou tablette MJ selon le rôle serveur | rôle courant |
| `/sessions/{uuid}/tv` | TV commune, fond sombre, sans commande | toujours publique (`view=tv`) |

- **Joueur** : pas de grande carte. Narration : chat avec le MJ (case « Au MJ
  seulement »), fiche, inventaire, lore. Exploration : actions rapides (observer,
  fouiller, se déplacer, parler), découvertes, inventaire. Combat : PV, CA,
  déplacement restant, ressources, choix de cible, « Attaquer » et « Finir mon tour ».
  Les actions partent au MJ IA (`POST /actions`) s'il est relié, sinon en message au MJ.
- **TV** : narration = image de scène + mini-carte (position du groupe, brouillard),
  dernière narration en sous-titre (texte immédiat, voix Piper phrase par phrase et
  voix du navigateur en secours, voir [voice.md](voice.md)) et bandeau PV ; exploration = carte
  avec brouillard, image du lieu, ambiance MP3 en boucle ; combat = battlemap et
  initiative (type PJ / ennemi). Son et voix ne démarrent qu'après « Activer le son ».
- **MJ** : mêmes modes en omniscient. Barre d'actions rapides (message privé à un
  joueur, révéler un élément ou un pion caché). Narration : scénario, prochaine étape,
  but, titre du lieu, état des joueurs, narration officielle et conseils privés.
  Exploration : carte complète, brouillard, éléments cachés, pions, image/ambiance.
  Combat : carte, initiative avec statistiques PNJ, PV, dés secrets.

### Vue MJ v1.2 (MJ-6 à MJ-8, PI-9)

- **En haut, dans les trois modes** : bouton de changement de mode et horloge de jeu, toujours affichée au
  MJ (avec « cachée aux joueurs » quand il l'a masquée).
- **Narration** : scénario avec la scène en cours (`notes.current_scene`) et la prochaine étape ; bouton
  « Hors scénario » (`notes.off_script`, déclaré d'un clic, PS-18) ; emplacement « Contenu préparé de la scène »
  (vide tant que la préparation du scénario n'est pas branchée) ; état des joueurs ; volet « Mémoire de
  campagne » (voir [memory.md](memory.md)) ; panneau « Le temps
  passe » : ellipse (10 min, 1 h, 8 h, 1 jour ou durée libre) et repos court ou long, qui avancent l'horloge par
  le moteur de règles et listent les états expirés (voir [rules-engine.md](rules-engine.md)). Pas de mode
  repos, ellipse ou commerce : le commerce passe par l'inventaire et la bourse de la fiche.
- **Exploration** : carte entière sans brouillard ; éléments cachés (pièges d'abord) et zones cachées, chacun
  révélable ; lieux non visités (éléments `place` avec `visited: false`, bouton « Visité ») ; actions rapides :
  révéler, message privé, jet secret (voir [hidden-rolls.md](hidden-rolls.md)). Dans les trois modes, le panneau
  « Jets cachés » gère jets secrets, jets demandés à difficulté cachée, révélation et annulation.

### Carte d'exploration (CDC Direction artistique, lot 2)

EX-DA-1, EX-DA-2 et EX-DA-4, rendus par `<rpg-battlemap>` en mode exploration (TV, vue MJ) :

- **Niveau de la carte** `map.kind` : `world` (vue aérienne, sans grille), `region` (grille hexagonale très
  discrète, purement visuelle : positions, déplacements et gabarits restent aimantés aux cases) ou `place`
  (vue de dessus, grille carrée).
  Absent : grille carrée, comme avant. En combat, la grille est toujours carrée, quel que soit le niveau.
- **Fil d'Ariane** `map.path` : monde › région › lieu (1 à 3 noms), affiché au-dessus de la carte, le dernier
  marqué `aria-current="location"`, sur la TV, la vue MJ et l'écran « Voir la carte » du joueur. Le MJ règle niveau et fil d'Ariane dans le panneau « Carte d'exploration »
  (`map.update` avec la carte entière). Ils sont publics : le groupe sait où il se trouve.
- **Lieux d'intérêt** : les éléments `place` sont dessinés en losanges or avec leur nom ; un lieu caché
  (`visibility: gm`) n'apparaît qu'au MJ, en pointillés violets, et n'est jamais envoyé aux joueurs ni à la TV.
  Comme les créatures, un élément public (lieu, indice…) situé dans une zone non découverte (hors des zones
  révélées d'un brouillard actif, ou dans une zone toujours cachée) n'est pas envoyé non plus.
- **Épingle or du groupe** : au centre des personnages des joueurs, pointe sur le bord haut du plus haut d'entre eux.
- **Image peinte** : l'asset de la carte (`asset_ref`), bords assombris. **Repli** : sans image, fond neutre
  de la charte (`--da-surface`) et grille seule.

Les nuages du brouillard relèvent du lot 4 ; le brouillard actuel (lot 1) reste inchangé. Le MJ IA n'a pas
encore d'outil MCP pour modifier la carte : niveau et fil d'Ariane se règlent depuis la tablette MJ ou par
REST/WS. Preuves : `tests/test_exploration_map.py` (modèle, projection par rôle), `tests/test_exploration_browser.py`
(TV et vue MJ, captures dans `docs/proofs/da-lot2/` ; l'image « peinte » des captures est synthétique).

## Carte du monde (CDC Carte du monde et voyages, lot 1 : MO-1 à MO-4, MO-16)

`state.map.world_map` (public, absent par défaut) fait montrer aux écrans, en exploration, la carte du codex à la place du plateau :
`map/<slug>` pour une carte précise, `world` pour la carte du monde de l'univers (sans carte, la liste des lieux connus : lieux
placés sur les cartes visibles, puis lieux publics du plateau). Le MJ règle la vue dans « Carte d'exploration » (« Montrer la
carte du monde » / « Revenir au plateau ») ; un clic de sa part sur une région envoie `map.update` avec `world_map`, `kind` (le niveau de la
carte) et `path` (le fil d'Ariane) : la télé et les joueurs suivent. Le joueur peut aussi ouvrir une région sur son téléphone
(« Voir la carte ») sans changer l'écran des autres ; il retrouve la vue partagée quand le MJ la change. Texte en français, ou en anglais avec `?lang=en`.

Lecture (`rpg_table/world_map.py`, contrat du codex : `docs/universe-maps.md` du codex, inchangé) :

- `GET /api/v1/sessions/{id}/world-map?lang=&view=` : les cartes visibles (`items`, avec `places` et `areas`) et la carte du monde
  (`world`). Joueurs et télé (`view=tv`, ou compte du MJ sur la télé) : `projection=players` côté codex, liste blanche de champs
  côté table ; une terre inconnue ou un lieu secret n'est jamais relayé (ni nom, ni contour, ni position). Le MJ : vue complète, avec
  l'état de chaque lieu et zone ; jamais murs, lumières ni origine d'import.
- `GET /api/v1/sessions/{id}/world-map/{slug}/image?size=512|1024|2048&view=` : l'image, voilée côté serveur par le codex hors des
  terres connues pour les joueurs et la télé (MO-2) ; `no-store`. Le téléphone demande 1024 px, les grands écrans 2048.

Passage sans attente (MO-16) : la liste de toutes les cartes est lue une fois (relue toutes les 20 s, sans clignoter : une terre
révélée apparaît seule) ; aller d'une carte à l'autre ne fait aucun appel. Dès qu'une carte est affichée, les images des cartes
qu'elle ouvre et de sa carte parente sont préparées. L'ancienne carte reste à l'écran tant que la nouvelle n'est pas prête : jamais
d'écran de chargement. Preuves : `tests/test_world_map.py` (par rôle) et `tests/test_world_map_browser.py` (390 px, télé, MJ, FR + EN).

## Voyages (CDC Carte du monde et voyages, lot 2 : MO-6 à MO-8)

Le voyage appartient à la **campagne** (tables `travelrecord` et `traveloperation`, créées au démarrage comme les autres
tables additives) : la position du groupe et son trajet passé se retrouvent à la séance suivante. Coordonnées en fractions
de l'image d'une carte du codex (`map/<slug>`), comme ses lieux. Code : `rpg_table/travel.py`, `frontend/src/components/Travel.tsx`.

- `GET /api/v1/sessions/{id}/travel` : `{map_id, position, trail, scales, route, decision, revision}`. Joueurs et télé :
  sans l'itinéraire du MJ tant qu'il n'est pas validé (il peut viser un lieu secret), sans `author_sub`, et seulement
  l'échelle des cartes où le groupe est ou va (l'id d'une carte cachée ne sort pas). `decision` : le dernier refus ou arrêt
  d'un itinéraire que les joueurs ont vu, et sa raison, montrés à tous jusqu'au prochain itinéraire.
- `POST /api/v1/sessions/{id}/travel` (`operation_id` rejouable, même réponse ; même id avec un autre contenu : 409) :
  - `propose` (joueur ou MJ) : `map_id`, `waypoints` `[{x, y}]` et/ou `to_place` (un lieu de la carte), `pace`
    (`slow`/`normal`/`fast`), `terrain`, `road`, `mounted`, `distance_miles`. Le départ est la position du groupe sur cette
    carte. La carte et le lieu sont cherchés dans la projection de l'appelant : pour un joueur, un lieu secret n'existe pas
    (404 `unknown_place`, comme un lieu inconnu). La distance vient de l'échelle de la carte, sinon de `distance_miles`
    (422 `distance_required`). rpg-rules estime la durée (`estimate_duration`, paquet 1.12.0 : rythme, terrain, bonne route,
    monture) ; une voie d'eau est renvoyée au MJ (`estimate: null`, `referral`). Un voyage en cours : 409 `travel_in_progress` ; un joueur face à un
    itinéraire déjà en attente : 409 `route_pending` (le MJ tranche d'abord). Moins d'un mile : une étape, l'horloge avance
    de la durée estimée.
  - `withdraw` : l'auteur d'un itinéraire en attente le retire (joueur compris ; 404 pour un autre).
  - MJ seul (403 pour un joueur) : `place` (`map_id`, `x`, `y` : l'épingle, le trajet passé repart de là), `scale`
    (`miles_across` : largeur de l'image en miles pour la campagne, `null` la retire), `validate` (avec `days` si les
    règles n'ont pas donné la durée), `refuse`, `stop` (arrête un voyage en cours là où est le groupe), `advance`.
  - `advance` (« Jour suivant ») avance l'horloge de la table (`POST /clock`, mêmes expirations d'états) d'une journée de
    24 h, et la dernière du reste du trajet (`elapsed_seconds` de l'estimation) ; l'épingle avance d'autant le long de
    l'itinéraire (`miles_per_day` de rpg-rules), le trajet passé s'allonge ; `status: arrived` à l'arrivée.
- Événement `travel.updated` à chaque changement (projection joueur pour les joueurs et la télé, vue complète pour le MJ).
- MJ IA : un itinéraire proposé par un joueur lui part en tour `travel_route` (visible du MJ seul) ; il tranche par l'outil
  MCP `decide_route`, l'hôte humain ne tranche pas à sa place (409 `ai_gm_decides`, sauf reprise en main). Outils MCP :
  `get_world_maps`, `get_travel`, `place_party`, `propose_route`, `decide_route`, `advance_travel`, `halt_travel`,
  `resume_travel`, `plan_travel_encounter`.

Rencontres en route (lot 3 : MO-10, MO-11), MJ seul (humain depuis le panneau du voyage, MJ IA par MCP) :

- `halt` (`route_id`, `at` : moment de la journée en cours, 0 < at < 1 ; `reason` : phrase dite aux joueurs ; `label`,
  `ref`, `draw_id` : la rencontre, MJ seul) arrête le voyage validé : l'horloge avance jusqu'à l'heure de la rencontre
  (`at` × la journée en cours), l'épingle jusqu'à sa position, `status: halted`. `draw_id` reprend un tirage du MJ dans
  ses tables aléatoires (404 s'il n'existe pas). Un moment déjà passé de la journée : 409 `moment_passed`.
- `resume` : `halted` → `validated` ; le `advance` suivant ne compte que le reste de la journée entamée, l'horloge totale
  du voyage reste celle de l'estimation (plus le temps joué pendant la scène). `stop` abandonne aussi un voyage arrêté.
- `plan` (`route_id`, `day`, `at`, `label`, `ref`) : rencontre prévue par le scénario sur un tronçon ; le jour venu,
  `advance` s'arrête à son heure (`encounter.source: scenario`) au lieu de finir la journée. 20 au plus par itinéraire.
- `route.encounter` (rencontre en cours) et `route.planned` ne sortent jamais vers un joueur ni la télé (vue et
  `travel.updated`) : ils ne voient que l'arrêt, sa position et `halt_reason`.

Écrans : épingle dorée du groupe et trajet passé en pointillés sur la carte du monde, pour tous (télé comprise) ;
« Tracer un itinéraire » sur le téléphone et la tablette (clics sur la carte, un clic près d'un lieu vise ce lieu) ; le MJ
valide, refuse, avance d'un jour, arrête, place le groupe et règle l'échelle. Preuves : `tests/test_travel.py` (par rôle,
horloge jour par jour, lieu secret, MJ IA), `tests/test_travel_encounters.py` (rencontre au 2e jour, rencontre prévue,
rien de la rencontre chez les joueurs, MCP) et `tests/test_world_map_browser.py` (390 px et tablette, FR + EN).

Découverte progressive (CDC Carte du monde, lot 4 : MO-9, MO-12 à MO-15) :

- `PUT /api/v1/sessions/{id}/world-map/places/{location_slug}` `{state: heard|visited|none}` (outil MCP `set_place_knowledge`) :
  le MJ courant, humain ou MJ IA (`table:write`), note un lieu **entendu** (un PNJ en parle) ou **visité** (le groupe le traverse),
  ou l'oublie. La table appelle `PUT /universes/{slug}/place-knowledge/{location_slug}` du codex avec sa délégation `reveal` sur la
  campagne (accordée par le hub à chaque préparation de partie) : une campagne préparée avant ce lot la reçoit à la prochaine
  préparation ; d'ici là, 503. Lieu absent : 404 ; lieu réservé au MJ : 422. Le jeton de la table porte `codex:read` et
  `codex:reveal` (le codex lit le contexte de la campagne). Quand le MJ IA reparle d'un lieu déjà visité (`heard`), il reste
  visité ; le MJ humain note ce qu'il choisit, et `none` remet à zéro. Le MJ IA (jeton de service) est refusé dans une partie à MJ humain ou quand l'hôte a repris la
  main (409 `human_gm_present`, comme pour l'ambiance). Puis la salle reçoit `world_map.changed`, sans contenu : chaque écran relit sa propre projection (et
  ses épingles), rien du lieu ne passe par la salle.
- Ce que reçoivent joueurs et télé reste la projection du codex : un lieu entendu arrive **flou et nommé**, à l'emplacement
  approximatif calculé par le codex (`approximate: true`, jamais la position exacte) ; visité, il est net. Un lieu secret n'est
  jamais relayé avant sa découverte (tests par rôle, télé comprise).
- Le MJ voit sous la carte « Ce que sait le groupe » : chaque lieu placé ou région qui représente un lieu, son état, et les
  gestes « Entendu », « Visité », « Oublier » (sauf pour un lieu connu de tous au départ) ; un refus définitif (lieu réservé
  au MJ, absent, MJ humain) est dit tel quel. Le co-hôte en lecture seule ne les a pas.
- **Épingles du joueur** (MO-14, MO-15, CJ-5) : « 📍 Épingler », puis un toucher sur la carte, un titre et une note. L'épingle est
  une entrée « lieu » de son carnet (`pin = {map: codex:map/<slug>, x, y}`), relayée à rpg-characters comme toute note
  (`POST /notebook`, `GET /notebook?map=`) : privée par défaut, visible du groupe si le joueur coche « Partager avec le groupe »
  (ou la partage ensuite depuis son carnet). La télé et le MJ n'en montrent aucune. Preuves : `tests/test_world_map.py`,
  `tests/test_notebook.py`, `tests/test_world_map_browser.py`.

## Changement de vue sans attente (CDC Accès rapide aux tables, lot 3 : ART-11 à ART-13)

Narration, exploration et combat sont des vues d'une même table : un `state.updated` change `state.mode` et l'écran
suit dans la page ouverte, sur la même connexion WebSocket, sans rechargement ni écran de chargement (objectif : moins
d'une seconde). La carte du monde en est une aussi (section suivante) et suit ces règles.

**Vue suivante préparée** (`frontend/src/hooks/useNextView.ts`, tablette MJ et TV) : tant que la vue courante n'affiche pas
la carte (narration), le navigateur demande à l'avance le fichier de la carte et les portraits des pions, à la même
adresse que la carte, puis les garde décodés. Ordre probable : narration → exploration ; exploration → combat puis narration ;
un combat déjà lancé passe devant. Le téléphone du joueur n'affiche pas de grande carte : rien n'est préparé.

Rien de secret n'est préparé (ART-17) : seules les images de l'état reçu, déjà projeté par rôle par le serveur, sont demandées ;
la TV et les joueurs ne demandent jamais l'image d'un pion non public, même présent dans l'état. Les fichiers de carte restent
`no-store` et masqués par le serveur selon le brouillard : la préparation ne les met pas en cache, elle ne change aucun contrat.
Preuves : `tests/test_views_browser.py`.

## Visibilité côté serveur

Le serveur projette l'état pour chaque destinataire à l'envoi, au snapshot et au
rejeu ; le client joueur ou TV ne reçoit jamais :

- les notes MJ (`notes` : scénario, prochaine étape, but, scène en cours, hors scénario) ;
- le suivi des lieux visités (`visited`), retiré même des éléments révélés ;
- les éléments `visibility: gm` (indices, objets, pièges, passages… non révélés), ni les éléments publics
  situés dans une zone non découverte (lot 2 de la direction artistique) ;
- les pions `gm`, ni, quand le brouillard est actif, les pions non-PJ situés hors des
  zones révélées (ils disparaissent aussi de l'ordre d'initiative projeté) ;
- les pixels hors zones révélées : `GET /assets/{uuid}/file` renvoie pour la carte une
  image PNG où ces cases sont noires (Pillow) ;
- les messages privés dont il n'est ni l'auteur ni le destinataire.

`view=tv` (reprise WS, `GET /party`, `GET /media`, fichiers) force la projection
publique sans sujet : un MJ connecté sur la TV n'y voit ni secret ni message privé.

## Rattacher la télé (P-5)

La télé n'a pas de compte : elle affiche un code, l'hôte la rattache depuis son salon
(rpg-hub) ou depuis sa table (panneau « Télé » de la vue MJ, `TvLink.tsx`, YVE-539 : mêmes routes
`tv-pairings` ci-dessous, code inconnu ou expiré et trop d'essais expliqués en français ; chaque télé
rattachée y est détachable). Une télé ouverte dans le navigateur du MJ (même session navigateur) est
sa vue publique `view=tv`, avec son identité : si le MJ se reconnecte dans un autre onglet, le jeton CSRF
de l'onglet de la télé est périmé ; le 403 de sa présence relit alors l'identité et le contexte au lieu
de s'afficher, et `POST /auth/presence/start` refusé répond une page en français (navigateur) plutôt
que le JSON brut. L'ancien flux du lot 3 (la télé saisissait un code du salon, `POST /tv/pair`,
`tv_code` de `/prepare`) est retiré ; `/prepare` ne donne plus que `tv_url` (`{table}/tv`).

- `GET /tv` (sans compte) : si le cookie `__Host-rpg-tv` (dev `rpg-table-dev-tv`) désigne
  une télé rattachée, 303 vers `/sessions/{id}/tv`. Sinon la télé est créée ou reprise
  **en attente**, avec un code de 6 caractères (CDC Écran salle, ES-5 ; `ABCDEFGHJKMNPQRSTUVWXYZ23456789`,
  unique parmi les télés en attente, valable 5 min prolongées à chaque affichage), le
  code en grand, un QR SVG (segno) vers `{TABLE_HUB_ORIGIN}/tv/{code}` et
  `<meta http-equiv="refresh" content="3">` (sans JavaScript) jusqu'au rattachement. Le code
  change toutes les 5 min même si la page reste ouverte : un code non utilisé expire (ES-4) (la page affiche le nouveau).
  Au plus 10 nouvelles télés par minute et par adresse (429). Au-delà de 1000 télés en
  attente, les moins récemment rafraîchies sont oubliées ; une télé rattachée ne l'est jamais.
  La limite par adresse suppose l'adresse réelle du client : `rpg_table.cli serve` lance
  uvicorn avec les en-têtes de proxy, qui ne sont crus que depuis `FORWARDED_ALLOW_IPS`
  (défaut 127.0.0.1). Derrière Traefik (`compose.traefik.yaml`), mettre l'IP ou le
  sous-réseau de Traefik dans `TABLE_FORWARDED_ALLOW_IPS`, sinon toutes les télés partagent
  l'adresse de Traefik et donc la même limite.
- Fin de partie : `POST /end` (table) détache tout de suite les télés de la session (WebSockets
  fermées en 4401) ; une partie close sur le hub (état `closed`) détache la télé dès sa
  première lecture (404, puis 401 ; une WebSocket ouverte est fermée à son message suivant), et `/tv` la remet en attente avec un nouveau code. Le
  front de la télé traite un 404 sur sa session comme une fin et revient sur `/tv`.
- Avant le démarrage, la télé rattachée sert de **point de ralliement** (ES-3,
  `TvRally.tsx`) : QR vers la page du siège sur le hub (`{TABLE_HUB_ORIGIN}/games/{id}/seat`, où un joueur
  membre choisit son personnage ; le salon `/games/{id}` est réservé à l'hôte ; jamais le lien d'invitation) et joueurs connectés (présents au hub depuis moins de 90 s),
  relus toutes les 3 s. Routes réservées à la télé de CETTE partie (compte 403, télé en
  attente 401, autre partie 403, paramètre de requête 422) :
  `GET /api/v1/sessions/{id}/tv-lobby` → `{"join_url", "players": [{"name", "role"}]}` (nom du
  personnage ou null, rôle `gm` ou `player` ; ni sujet, ni fiche, ni jeton) et
  `GET /api/v1/sessions/{id}/tv-lobby/qr.svg`.
- Hôte = utilisateur MJ de la session (autorisation de `POST /prepare`, partie démarrée
  ou non) ; joueur 403, non-membre 404, télé 403 :

| Route | Corps / réponse |
|---|---|
| `POST /api/v1/sessions/{id}/tv-pairings` | `{"code": "4f7-k2m"}` (casse, espaces, tirets indifférents) → 201 `{id, paired_at, last_seen_at}` ; code inconnu, déjà utilisé ou expiré : 404 `tv_code_unknown` ; au-delà de 10 échecs par minute pour la session ou pour l'hôte, ou de 100 pour tout le service : 429 (même pour le bon code) |
| `GET /api/v1/sessions/{id}/tv-pairings` | `{"items": [{id, paired_at, last_seen_at}]}` (dates ISO UTC, `last_seen_at` null avant la première lecture) |
| `DELETE /api/v1/sessions/{id}/tv-pairings/{id}` | 204 ; 404 si inconnu dans cette session |

Le détachement révoque tout de suite : WebSockets de la télé fermées en 4401, REST en
401 ; le même cookie redevient « en attente » et `/tv` affiche un **nouveau** code. Le
front de la télé (`Tv.tsx`) revient alors sur `/tv` ; sans WebSocket (avant le début de la
partie), il revérifie son rattachement toutes les 3 s. Les routes `tv-pairings` refusent
tout paramètre de requête (422). Rattachée, la télé garde les
garanties du lot 3 (`authorize_tv`) : lecture seule de SA session, vue publique
(`view=tv`, rôle joueur sans sujet), y compris pour `GET /media` ; aucune identité de
télé n'est acceptée par MCP. Les télés vivent dans la base privée du navigateur
(`browser.sqlite`, table `browser_tv_device`) ; `tablepreparation.tv_code` reste en base
sans être exposé (pas de migration).

### Écran salle : suivi automatique et pilotage par le MJ (CDC Écran salle, lot 1)

**ES-7.** La télé n'a rien à demander pour suivre la partie : chaque `mode.set` produit un `state.updated` diffusé à tous
les écrans, et la télé bascule entre narration, exploration et combat dès sa réception (moins d'une seconde, mesuré
dans `tests/test_tv_screen.py` côté serveur et `tests/test_tv_screen_browser.py` dans le navigateur).

**ES-8.** L'état d'affichage de l'écran est un champ public de l'état de la séance, `state.screen`, versionné comme le
mode : il est donc **commun à tous les écrans de la partie** (lot 2) et **relu à la reconnexion** (snapshot de reprise,
`GET /state`). Par défaut `{"mode": "follow", "content": null, "zoom": null}`.

| `mode` | L'écran montre | `content` | `zoom` |
|---|---|---|---|
| `follow` | la vue de la table, selon son mode (suivi automatique) | interdit | permis : agrandit la vue suivie |
| `show` | l'image imposée par le MJ, en plein écran | requis | permis : agrandit l'image |
| `pause` | l'image d'ambiance en plein écran avec « Pause », ou l'écran sombre | facultatif | interdit |

- `content` : `{"kind": "image"|"map"|"document", "asset_ref": "media:asset/<uuid>", "title": "…"}` (titre facultatif,
  120 caractères). `kind` ne change que la présentation (un document est posé sur fond clair, une carte et une image
  occupent l'écran). L'asset doit être une **image publiée dans la séance** (`media.published` de type `scene`,
  `battlemap` ou `token`, publique ou privée) ; sinon 422 `screen_media_unknown`.
- `zoom` : `{"x", "y", "scale"}`, centre en fraction de l'affichage (0 à 1) et facteur de 1 à 4.
- Commande : `PUT /api/v1/sessions/{id}/screen` ou WS `screen.set`, corps `{operation_id, expected_version, mode,
  content?, zoom?}` : l'état entier voulu (un champ omis vaut `null`) ; `{"mode": "follow"}` rend le suivi automatique.
  Réservée au **MJ humain** (joueur, télé : 403 ; le MJ IA, identité de service, 403 : l'écran se pilote depuis le
  téléphone du MJ). Reçu et rejeu comme les autres commandes MJ ; diffusion `state.updated` avec `change.type =
  "screen.set"`. Un `PUT /state` complet (éditeur de carte, MJ IA) ne touche jamais `state.screen`, ni l'annulation d'un tour du MJ IA (`guard.undo`).
- **Document privé.** Une image publiée en privé (`visibility: gm`) ne quitte pas l'écran du MJ, sauf pendant que le
  MJ la montre (`show`) ou la met en pause sur l'écran : `GET /media/{uuid}/file?view=tv` la sert alors **à la télé
  seule** (identité de télé, ou MJ demandant la vue télé). Un joueur ne l'obtient jamais (404, même avec `view=tv`), elle
  n'entre pas dans `GET /media` des joueurs ni de la télé, et le retour au suivi la retire aussitôt (404). Montrer est
  donc le geste explicite de révélation, limité à l'écran de la salle ; l'image n'est pas révélée dans rpg-media.
- Téléphone du MJ : panneau « Écran salle » de la vue MJ (`RoomScreen.tsx`, FR + EN) : choix d'une image publiée
  (marquée « privée » si besoin ; aucune n'est choisie d'office, une pause sans choix reste sombre), montrer comme image, carte ou document, légende, mise en pause avec l'image choisie,
  retour au suivi ; zoom ×1,5, ×2 ou ×3 centré d'un toucher sur l'aperçu. Télé : `ScreenStage` dans `Tv.tsx`.

### Écran salle : vision combinée du groupe (CDC Écran salle, lot 3)

**ES-9.** Une télé appairée n'a pas de compte : le serveur la traite toujours en audience publique (rôle `player`, sans
sujet) et, sur une carte à murs, lui applique la **vision combinée du groupe** (MV-8). Elle ne reçoit donc, en REST comme
en WebSocket, ni ce que le MJ voit à travers son brouillard, ni un jeton, un élément ou une porte secrète cachés, ni un
jet caché (seulement l'indicateur `gm.rolling`), ni une image privée non montrée, ni les notes, messages privés et
dessins privés du MJ. Le **zoom** du MJ (`state.screen.zoom`) n'est qu'un agrandissement, dans la télé, de cette vue déjà
filtrée : zoomer sur une zone que le groupe ne voit pas grossit le noir, il ne demande rien de plus au serveur. Toutes les
télés d'une partie reçoivent le même état et les mêmes événements. Tests par rôle : `tests/test_tv_group_vision.py`
(vrai hub, vraie télé par cookie ; ignorés en CI faute de dépôt rpg-hub voisin, à lancer en local).

### Écran salle : plusieurs écrans et reconnexion (CDC Écran salle, lot 2)

- **Plusieurs écrans** : une partie accepte autant de rattachements que l'hôte en fait (une télé et un
  vidéoprojecteur, par exemple). Chaque écran a son cookie, son code et son rattachement ; tous reçoivent le
  même flux public (`view=tv`) et passent ensemble d'un mode à l'autre. Détacher l'un (`DELETE …/tv-pairings/{id}`)
  ferme ses WebSockets (4401) et ne touche pas les autres.
- **Reconnexion automatique** : le rattachement (cookie de la télé, `browser_tv_device`) est gardé dans la base de la
  table, pas dans la mémoire du service. Un redémarrage du service (ou une coupure qui ferme la liaison) ferme la WebSocket ; `useGameWebSocket` reprend
  seul (essai toutes les 1 à 2,5 s, tout de suite au retour du réseau), renvoie `resume` avec le dernier `seq`
  et reçoit l'instantané courant. L'écran reste affiché avec « Connexion perdue » pendant la coupure, sans
  nouveau code. Seul un 1008 ou 4401 (détachement, fin de partie) renvoie sur `/tv`.
- Preuves : `tests/test_tv_pairing.py` (deux télés, même instantané, détachement isolé) et
  `tests/test_tv_browser.py` (deux contextes de navigateur : bascule de mode visible sur les deux, détachement d'un
  seul écran, redémarrage du service).

## Commandes MJ (REST, WS, MCP)

Toutes exigent `table:write`, le MJ courant, `operation_id` stable et
`expected_version` ; un retry rend le même reçu, un corps modifié donne 409.

| REST | WS | Corps |
|---|---|---|
| `POST /mode` | `mode.set` | `mode` |
| `PATCH /fog` | `fog.update` | `enabled?`, `revealed?` (liste complète de rectangles `{x,y,w,h}`, 256 max, dans la carte) |
| `PUT /fog` | `fog.update` avec `fog` | `fog` : liste complète des zones toujours cachées (100 max), voir [battlemap.md](battlemap.md#brouillard-de-guerre) |
| `PATCH /notes` | `notes.update` | `notes?` `{scenario,next_step,goal,current_scene,off_script}` (objet complet), `scene?` `{title}` |
| `POST /elements` | `element.create` | `kind` clue/item/trap/door/place/note, `label{fr,en}`, `detail?`, `x?,y?`, `visibility` (défaut `gm`), `visited?` |
| `PATCH /elements/{uuid}` | `element.update` | `kind?`, `label?`, `detail?`, `visibility?`, `visited?` |
| `DELETE /elements/{uuid}` | `element.delete` | — |

`PUT /state` conserve mode, brouillard, éléments, notes et scène s'ils sont omis.
Redimensionner la carte rogne les zones révélées et retire la position des éléments
hors carte.

`POST /combat/end-turn` (WS `combat.end_turn`) passe au combattant suivant ; il est
permis au MJ ou au joueur propriétaire du PJ actif (`table:state`).

## Groupe et messages privés

`GET /party` lit les fiches chez characters (et les PNJ chez codex pour le MJ) :
PV courants/max/temporaires, CA, vitesse, états pour tous ; emplacements, ressources,
dés de vie, inventaire et sorts pour le propriétaire et le MJ ; statistiques des PNJ,
y compris cachés, pour le MJ seulement. Bornes : 12 PJ, 30 PNJ.

`chat.send` / `POST /chat` acceptent `to` : `gm` (joueur → MJ) ou le sujet d'un
participant (MJ seulement). Le journal hub, sans audience par joueur, reçoit ces
messages en visibilité `gm`. Migration v7 : colonne `chatevent.recipient`.

Médias : la publication `kind: "ambience"` accepte un asset audio MP3 révélé (type
`voice` côté media, en attendant un type dédié) sans consentement voix, puisque ce
n'est pas une voix de synthèse.

## Limites connues

- Pas de vidéo de lieu : rpg-media ne gère pas de type vidéo.
- Les dégâts des attaques et sorts ne sont pas sur la fiche characters : l'écran de
  combat propose cible + action, le MJ (humain ou IA) résout les dégâts.
- Les écrans MJ narration/exploration ne sont pas maquettés : version sobre dérivée
  de la vue combat.

## Vérification

`tests/test_table_modes.py` : diffusion du mode (joueur, TV, reprise), droits MJ,
MCP `set_mode`, brouillard (projection et image masquée), éléments et notes jamais
envoyés aux joueurs/TV, vue TV, messages privés (live, rejeu, `/events`, journal),
fin de tour joueur, résumé du groupe, migration. `tests/test_tv_pairing.py` : télé
rattachée par code (vrai hub), code faux ou expiré, limite, droits, détachement et
révocation, projection publique seule en REST, WebSocket et MCP ; `tests/test_tv_browser.py` :
page `/tv` dans Chromium (code, QR, rattachement, nouveau code après détachement).
`tests/test_modes_browser.py` :
Chromium sur les trois écrans (390 px, tablette, 1920 px) avec API/WebSocket
scriptés ; captures dans `docs/proofs/lot1/` (`TABLE_SCREENSHOTS=<dossier>`).
