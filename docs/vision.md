# Murs, portes, vision et éclairage par personnage (lots 3, 4, 5 et 8)

CDC « Murs, portes, vision et éclairage » (v1.0), lot 3 : MV-5 à MV-13, MV-27, MV-28 ; lot 4 (éclairage) : MV-14 à
MV-18 ; lot 5 (portes) : MV-19 à MV-23 ; lot 6 (déplacements) : MV-24 à MV-26 ; lot 7 (rendu) : MV-11, MV-13, MV-28 ; lot 8 (MJ IA) : MV-29. Chaque joueur ne reçoit que ce
que voit son personnage, calculé par la table ; la télé reçoit la vision du groupe ; le MJ voit tout. Code :
`rpg_table/vision.py` (lignes de vue), `rpg_table/vision_store.py` (murs, mémoire, audiences), `state.project_state`.
Tests : `tests/test_vision.py`, `tests/test_vision_roles.py`, `tests/test_vision_browser.py`,
`tests/test_light_vision.py`, `tests/test_light_roles.py`, `tests/test_door_roles.py`, `tests/test_vision_mcp.py`,
`tests/test_pathing.py`, `tests/test_move_walls.py`, `tests/test_move_walls_browser.py`, `tests/test_altitude_vision.py`.

## Murs de la carte

Les murs sont ceux du codex (rpg-codex, `docs/walls.md`) : segments en fractions de l'image, origine en haut à gauche,
`kind` `wall` / `window` / `door`, `door` `open` / `closed` (défaut) / `locked`, `secret`, `dc` (1 à 40), `discovered`.
La table les garde **hors de l'état** de la séance (table `mapwalls`, par campagne et image de carte `map.asset_ref`,
`none` sans image) : une porte ouverte le reste d'une séance à l'autre, et ni les murs ni les secrets ne partent avec
les `state.updated`.

| Route / commande WS | Corps | Droits |
|---|---|---|
| `PUT /walls`, WS `walls.update` | `operation_id`, `expected_version` et soit `walls` (liste complète, 5 000 au plus, `[]` retire tout), soit `source: "codex:map/<slug>"` | MJ courant (`table:write`) |
| `GET /walls` | `{map_key, revision, walls}` de la carte courante, secrets et difficultés compris | MJ courant |
| `PUT /walls` (lot 4) | `lights` facultatif : lumières de la carte, remplacées si données ; avec `source`, celles de la carte du codex | MJ courant |
| `POST /ambiance`, WS `ambiance.set` | `operation_id`, `expected_version`, `ambiance` : `clock`, `day`, `dusk`, `night`, `underground` ou `null` | MJ courant |
| `POST /lights/toggle`, WS `light.toggle` | `operation_id`, `expected_version`, `on`, `light_id` (lumière de la carte) ou `token_id` (lumière portée) | MJ ; joueur pour la lumière portée par son PJ |
| `POST /doors`, WS `door.update` | `operation_id`, `expected_version`, `wall_id`, `door?` (`open`, `closed`, `locked`), `discovered?` | MJ courant |
| `POST /scene3d/props`, WS `scene3d.prop` | `operation_id`, `expected_version`, `element` (`prop:<id>`), `state` ; carte 3D : voir [cartes 3D](maps-3d.md) | MJ courant |
| `POST /doors/use`, WS `door.use` | `operation_id`, `expected_version`, `wall_id`, `token_id`, `method?` (`pick`, `force`) | MJ ; joueur pour son PJ adjacent |
| `GET /vision/party` | ce que perçoit chaque PJ (MV-29) | MJ courant (MJ IA) |
| `POST /vision/explored`, WS `vision.explore` | `operation_id`, `expected_version`, `action` `reveal` ou `reset`, `area` `{x, y, w, h}` (absent : toute la carte), `characters` (absent : tout le groupe) | MJ courant |

`source` copie les murs d'une carte du codex (importée de Foundry VTT ou d'un fichier Universal VTT, détectée ou
dessinée dans le Studio), lue en entier avec le jeton de service de la table (`campaign_ref` de la séance) ; une carte
illisible ou invalide est refusée (`422`), jamais appliquée à moitié. Un message WebSocket est limité à 64 Kio : un
grand ensemble de murs passe par REST. Chaque commande crée une version et un `state.updated` (`change.type`
`walls.update` avec le nombre de murs, ou `vision.explore` avec l'action) : chaque écran reçoit sa nouvelle vue.
Rejeu idempotent comme les autres commandes de carte.

## Ce que voit un personnage

- Un **mur** bloque la vue ; une **fenêtre** ne la bloque pas ; une **porte ouverte** ne bloque rien ; fermée ou
  verrouillée (secrète ou non), elle bloque comme un mur (MV-4, MV-19).
- Une case est vue quand le segment du centre de l'emprise du jeton au centre de la case ne traverse aucun mur qui
  bloque la vue. Les cases de l'emprise sont toujours vues. L'image est étirée sur la grille : une fraction `x` vaut
  `x × width` cases.
- Calcul par balayage angulaire (numpy) : le mur le plus proche ne change qu'aux extrémités et aux croisements de
  murs ; chaque case n'est comparée qu'aux murs des intervalles voisins. Résultat mis en cache par position ; un
  déplacement ne recalcule que le jeton déplacé.
- Lumière et vision dans le noir (lot 4) restreignent cette ligne de vue, voir « Éclairage ».
- Hauteur (MV-30, MV-31, CDC Hauteur et altitude, lot 3, HA-12) : voir « Hauteur des murs et zones d'altitude ».

## Audiences

| Audience | Vision |
|---|---|
| Joueur | Union des jetons de PJ publics qu'il contrôle (`owner_sub`, MV-5, MV-6) |
| Télé appairée (jeton TV) | Union de tous les PJ publics de la carte (MV-8) ; un MJ en vue télé la reçoit aussi |
| MJ, MJ IA | Tout (MV-9) ; `vision: {walls, status}` dans son état, plus `cells` et `light` pour l'écran du MJ (WebSocket, ses nuages, lot 7) |

Un joueur qui demande la vue télé (`view: tv`, « Voir la carte ») reçoit la projection publique, mais toujours avec la
vision de **ses** personnages : la vue télé n'ajoute jamais ce qu'ils ne voient pas.

Sur une carte **sans murs**, rien ne change : pas de champ `vision`, tout est visible comme avant. Les outils du MJ
(brouillard `enabled` / `revealed`, zones `hidden`, voir [battlemap](battlemap.md)) s'appliquent **en plus** de la
vision.

Projection joueur et télé sur une carte avec murs :

- `vision.cells` : une chaîne de `width × height` caractères, ligne par ligne : `0` non explorée, `1` explorée hors de
  vue (grisé), `2` visible (MV-11, MV-13). Le rendu (nuages, grisé : lot 7 et lot 4 de la DA) ne lit que cela.
- Jetons : les PJ sont toujours envoyés. Une créature dont une case est visible arrive avec `perception: "seen"`.
  Une créature **repérée** sans être vue (`spotted_by` d'un personnage de l'audience, posé par le MJ : bruit, jet de
  Perception) arrive en silhouette : identifiant, position, taille, `Créature inconnue`, `codex:npc/unknown`, aucun
  portrait ni état, `perception: "spotted"` (MV-12). Toute autre créature n'est **pas envoyée**, même dans une zone
  explorée (MV-7).
- Éléments placés (lieux, indices publics) : envoyés seulement sur une case explorée ou visible.
- Les murs, portes, `spotted_by`, difficultés ne sont jamais envoyés.
- L'image de la carte (`GET /assets/{uuid}/file`) est noircie côté serveur sur les cases non explorées de l'audience.
- Événements : aucun ne nomme une créature hors de perception, pas même par son identifiant : les entrées qui la citent
  (effets, notices, cibles…) sont retirées et toute autre mention vaut `null` ; l'événement, et sa version, arrivent
  quand même. Même règle en direct, à la reprise et dans l'historique (`GET /events`), qui projette chaque état passé
  avec la vision de ses propres positions. Un jet résolu par un joueur ne voit que les créatures que perçoivent ses
  personnages.

`PATCH /tokens/{uuid}` (WS `token.update`) accepte `spotted_by` (liste de `characters:character/…`, 20 au plus, `[]`
pour oublier) ; c'est une donnée du MJ.

## Éclairage (lot 4, MV-14 à MV-18)

- **Lumières posées** : celles de la carte du codex (`{id, x, y, bright, dim, color, on}`, position en fractions de
  l'image, rayons en pieds), copiées avec ses murs, ou données par le MJ (`PUT /walls`, `lights`). Table `maplights`,
  par campagne et image de carte, comme les murs ; jamais envoyées aux joueurs (`GET /walls` les donne au MJ).
- **Lumières portées** : `light` d'un jeton (`{bright, dim, color?, on}`, posée par le MJ, `PATCH /tokens`) ; elle part
  du centre du jeton et le suit. La lumière d'un jeton réservé au MJ (`visibility: gm`) n'éclaire rien tant qu'il n'est
  pas révélé : elle montrerait où il se tient. Allumer ou éteindre ne nomme jamais le jeton dans l'événement.
- **Ambiance** de la carte : `clock` suit l'horloge de jeu (`clock.seconds` modulo 24 h) : jour de 7 h à 18 h
  (lumière vive), crépuscule de 6 h à 7 h et de 18 h à 20 h (pénombre), nuit sinon (obscurité) ; `day`, `dusk`,
  `night`, `underground` (obscurité) sont forcés par le MJ. **Une carte sans lumière ni ambiance est éclairée partout**
  (comme au lot 3) ; dès qu'elle a des lumières sans ambiance choisie, l'ambiance suit l'horloge. `null` éteint
  l'éclairage.
- Niveau d'une case : celui de l'ambiance, relevé par chaque lumière allumée qui la voit (les murs et portes fermées
  arrêtent la lumière, pas les fenêtres) : lumière vive jusqu'à `bright`, pénombre jusqu'à `dim`.
- Un personnage voit une case en ligne de vue si elle est éclairée (pénombre ou mieux) ou à portée de sa **vision dans
  le noir**, qui y relève la lumière d'un cran (pénombre vue vive, obscurité vue en pénombre). Sans vision dans le noir,
  dans l'obscurité, il ne voit que sa lumière et les zones éclairées au loin.
- Une créature sur une case vue en **pénombre sans vision dans le noir** arrive en silhouette (`perception: "spotted"`,
  MV-12) ; vue en lumière vive ou à portée de vision dans le noir : `seen`.
- Projection joueur et télé : `vision.light` (même forme que `cells` : `0` obscurité, `1` pénombre, `2` lumière vive,
  telle que l'audience la perçoit, `0` hors de vue) et `vision.ambiance` (envoyée même quand l'horloge est cachée :
  les personnages voient s'il fait jour). Le MJ reçoit `vision.ambiance` et
  `vision.ambiance_setting`.
- **Sens** d'un jeton (`senses` : `darkvision_ft`, `passive_perception`) : remplis par la table à la création du jeton
  et au chargement des murs, depuis la fiche (`rules-context` de rpg-characters) ou, pour un PNJ avec stat block, le
  catalogue de rpg-rules (`light.monster_darkvision_ft`) ; le MJ les corrige (`PATCH /tokens`), `senses: null` les
  relit à la source (après une montée de niveau). Jamais envoyés aux joueurs.
- **Moteur de règles** (MV-18) : sur une carte éclairée, chaque créature envoyée à rpg-rules porte `light` (meilleur
  niveau de son emprise) et `darkvision_ft` (correction du MJ d'abord) ; le paquet 1.5.0 en tire les effets (désavantage
  en Perception dans la pénombre, échec de ce qui demande la vue dans l'obscurité).

## Portes (lot 5, MV-19 à MV-23)

- Projection joueur et télé : `vision.doors`, les portes que l'audience connaît près d'une case **visible** (une porte
  hors de vue montrerait ce qu'en fait une créature invisible) : `{id, c, door}` avec `door` `open` ou `closed` (une
  porte verrouillée paraît fermée : on l'apprend en essayant). Une
  porte secrète non découverte, une difficulté, `secret`, `discovered` ne sont jamais envoyés.
- **Un clic** (`door.use`) : le joueur ouvre ou ferme une porte connue touchant l'emprise de son PJ ou une case voisine
  (`409 door_not_adjacent` sinon). Une porte inconnue (secrète non découverte) répond `404`, comme une porte absente.
- **Porte verrouillée** : sans méthode, `409 door_locked` ; `method: "pick"` (test de Dextérité, Escamotage) ou
  `"force"` (Force, Athlétisme) : rpg-rules résout un test de caractéristique au DD de la porte (`dc`, 15 par défaut),
  la table tire le dé en public (total visible, jamais le DD : même principe que les jets cachés) ; réussite = porte
  ouverte ; échec = rien ne change (`door: "locked"`, sans nouvelle version). Une relance du même `operation_id` rend le
  même dé. Si rpg-rules ne tranche pas (renvoi, indisponible), le joueur reçoit `success: null`, la porte reste
  verrouillée et le MJ seul reçoit l'événement `door.referral` (`wall_id`, `token_id`, `method`) : il décide. Le moteur
  ne connaît pas encore la maîtrise des outils de voleur : l'Escamotage la remplace.
- **Porte secrète** : découverte par le MJ (`discovered: true`) ou automatiquement par la **Perception passive** d'un
  PJ (`senses.passive_perception`) à 10 ft au plus qui voit la porte : passive ≥ `dc` (−5 en pénombre perçue, rien dans
  l'obscurité). Rien n'est annoncé : la porte devient une porte normale dans `vision.doors` ; le MJ le lit dans
  `GET /walls` (`discovered`) et le journal du service (`secret_door_noticed`).

## Déplacements (lot 6, MV-24 à MV-26)

Code : `rpg_table/pathing.py`. Sur une carte avec murs :

- Un **mur**, une **fenêtre** et une porte **fermée ou verrouillée** (secrète ou non) bloquent le passage ; une porte
  **ouverte** ne bloque rien (MV-4, MV-19). Un pas d'une case à l'une de ses huit voisines est libre quand le segment
  entre les deux centres ne traverse aucun de ces murs (même géométrie que la vue : extrémités fermées, pas de diagonale
  qui se glisse entre deux murs joints ou au bout d'un mur ; un mur qui passe par le centre d'une case la coupe). Un grand jeton demande un pas libre pour chaque case de son
  emprise et aucun mur à l'intérieur de son emprise.
- `POST /tokens/{uuid}/move` (WS `token.move`, MCP `move_token`) part du **plus court chemin** (A*, une diagonale
  compte une case comme dans les règles de grille du SRD 5.2.1) : sans chemin, refus `409 move_blocked` (« Aucun
  passage : un mur ou une porte fermée bloque le chemin. » pour le MJ), sans nouvelle version. En combat, le déplacement coûte la
  longueur de ce chemin, et non plus la distance à vol d'oiseau.
- Les murs bloquent aussi le **MJ** (humain ou IA) ; son placement libre (`override_speed: true`, Maj enfoncée en
  glissant un jeton ou avec les flèches) passe outre, comme pour la vitesse.
- **Passe-muraille** (MV-25) : `PATCH /tokens/{uuid}` `through_walls: true` (MJ seulement, bouton « Passe-muraille »
  de la liste des pions) laisse ce jeton traverser les murs, `false` l'arrête de nouveau. Donnée du MJ, jamais envoyée
  aux joueurs.
- **Trajet proposé** (MV-26) : `GET /tokens/{uuid}/path?x=&y=` (MCP `find_path`), mêmes droits que le déplacement,
  rend `{token_id, path, cells}` (`path` : cases successives du coin haut gauche du jeton, départ et arrivée compris)
  ou `409 move_blocked`, le même verdict que le déplacement. La carte le trace pendant qu'on glisse un jeton et
  affiche le refus.
- Pour un **joueur**, le chemin (aperçu comme déplacement) ne passe que par les cases que connaissent ses personnages
  (explorées ou en vue, hors du brouillard du MJ : Mesure des distances, lot 3) ; seule la case d'arrivée peut être inconnue : dans le noir ou l'inexploré, on avance pas à
  pas. Ni un refus ni un coût de déplacement ne disent donc ce qui se trouve au-delà de ce qu'ils ont vu (une salle
  derrière une porte secrète non découverte répond comme une salle ouverte). Message : « Aucun passage connu : un mur
  ou une porte fermée bloque le chemin, ou il passe par où votre personnage n'est pas encore allé (avancez pas à
  pas). » Le MJ (humain ou IA) planifie sur toute la carte.
- Le calcul tourne hors de la boucle d'événements et s'arrête au-delà de 12 000 positions explorées (sans verdict :
  rien n'est bloqué) ; l'aperçu a son propre quota de requêtes, distinct de celui des déplacements.
- Carte sans murs : rien ne change. Un calcul en échec est journalisé (`route_failed`) et ne bloque jamais le
  déplacement.
- **A* ou recast-navigation-js** (MV-26b, CDC v1.2) : comparés sur une grande carte, une créature grande ou très
  grande et un déplacement hors grille, A* reste ; résultats et banc dans [trajet-comparaison.md](trajet-comparaison.md).

## Terrain difficile (Mesure des distances, lot 4, MD-15, MD-16)

Code : `rpg_table/vision_store.py` (table `mapterrain`, `terrain_cells`), `rpg_table/pathing.py` (`step_cost`),
`state.project_terrain`. Tests : `tests/test_difficult_terrain.py`, `tests/test_difficult_terrain_browser.py`,
`tests/test_pathing.py`.

- **Données** : zones `{id, c}` du codex (`docs/walls.md` de rpg-codex), un contour fermé en fractions de l'image (3 à
  100 points), 500 zones au plus. Comme les murs, elles vivent **hors de l'état**, par campagne et image de carte.
- **Arrivée en partie** : `PUT /walls` avec `source: "codex:map/<slug>"` copie aussi le terrain dessiné dans le Studio.
  Le MJ le dessine en partie : bouton « Terrain difficile » de la carte (un rectangle glissé au doigt), liste « Terrain
  difficile » du panneau des éléments pour retirer une zone ; commande `PUT /terrain` ou WS `terrain.update`
  `{operation_id, expected_version, difficult_terrain}` (liste complète, `[]` retire tout ; MJ courant). Une version et
  un `state.updated` (`change.type` `terrain.update`, `zones`).
- **Cases** : une case est difficile quand son centre est dans une zone (l'image étirée sur la grille).
- **Qui voit quoi** : le MJ reçoit `difficult_terrain: {zones, cells}` ; un joueur et la télé seulement
  `difficult_terrain: {cells}`, limité aux cases que connaît l'audience (vues ou explorées sur une carte avec murs, hors
  du brouillard du MJ partout), sans identifiant ni contour, et rien du tout s'ils n'en connaissent aucune. `cells` :
  `1` par case difficile, ligne par ligne, comme `vision.cells`. `GET /walls` rend aussi `difficult_terrain` (MJ).
- **Coût** (MD-16) : entrer dans une position dont l'emprise touche une case difficile coûte le multiplicateur des
  règles : 2 (SRD 5.2.1), ou la règle maison validée de l'univers `parameter/distances-difficult-terrain-multiplier`
  (contexte des règles maison du codex, en cache 30 s, lu seulement sur une carte qui a du terrain difficile ; codex
  injoignable : 2). Le trajet proposé (A*) contourne la boue quand c'est moins cher, aussi sur une carte sans murs ;
  en combat, le déplacement coûte ce qu'il dépense. `GET /tokens/{uuid}/path` (MCP `find_path`) ajoute
  `movement_cells`, déplacement dépensé en cases, à `cells`, longueur du trajet.
- **Rien de caché** : un joueur ne paie que la boue qu'il connaît. Une case difficile cachée par le brouillard ou jamais
  vue compte une case normale pour lui (aperçu comme déplacement), donc ni le coût ni le trajet ne la trahissent.
- Un passe-muraille (MV-25) traverse les murs mais reste ralenti par la boue.
- Pendant qu'on glisse un jeton, la carte trace le trajet proposé, sans murs aussi, et affiche le coût du déplacement
  quand le terrain difficile le rend plus cher que sa longueur.
- Le multiplicateur s'applique dans le calcul local de la table ; la méthode des diagonales en règle maison
  (`parameter/distances-diagonal-method`) n'y entre pas encore : une diagonale compte une case. Les lots 1 et 2 envoient
  ces cases au moteur (`measure_path`, `difficult_cells`).
- L'historique projette les états passés avec le terrain **actuel** de la carte, comme les murs.

## Hauteur des murs et zones d'altitude (CDC Hauteur et altitude, lot 3, HA-6, HA-7, HA-12 ; MV-30, MV-31)

Code : `rpg_table/vision.py` (`Walls.above`), `rpg_table/vision_store.py` (table `mapelevation`, `ground_cells`,
`ground`), `Rooms.altitude_on_ground`. Tests : `tests/test_altitude_vision.py`.

- **Hauteur des murs (HA-7)** : un mur porte une `height` facultative en mètres (`0 < height ≤ 1000`). Copiée du codex
  (`PUT /walls` avec `source`), la hauteur absente d'un mur prend celle de la carte, `wall_height` (3 m par défaut dans
  le codex). Un mur sans hauteur (posé par le MJ sans `height`, ou copié avant ce lot) cache à toute altitude, comme
  avant ; sa forme stockée ne change pas. `GET /walls` rend `height` (MJ seul, comme tout mur).
- **Vue par-dessus (HA-12)** : la hauteur d'un mur compte depuis le sol où il est posé (la case la plus haute sous
  lui, des deux côtés d'une ligne de la grille : un mur de 3 m sur un plateau de 4,5 m, ou le long de son bord, monte
  à 7,5 m ; il cache plutôt plus que moins). Un observateur plus haut que le haut d'un mur voit
  par-dessus ; à hauteur égale ou plus bas, le mur cache. L'altitude de l'observateur est celle de son jeton (`altitude_m`). La ligne de vue est calculée comme avant,
  sur les seuls murs au moins aussi hauts que l'observateur : un jeu de murs par hauteur atteinte, indexé une fois. La
  lumière ne passe pas par-dessus les murs (une source n'a pas d'altitude). Une créature en l'air derrière un mur reste
  vue par case, comme au sol.
- **Zones d'altitude (HA-5, HA-6)** : zones `{id, c, height}` du codex (contour comme le terrain difficile, `height`
  en mètres, 1 000 au plus ; 500 zones au plus), copiées avec les murs par `PUT /walls` `source`, gardées hors de l'état par campagne et
  image de carte. Le sol d'une case est la zone la plus haute dont le contour contient son centre, 0 ailleurs ; sous
  une emprise, sa case la plus haute. `GET /walls` rend `elevation_zones` (MJ) ; un joueur et la télé ne reçoivent ni
  zone ni sol.
- **Altitude prise (HA-6)** : un jeton déplacé ou créé sur une zone prend son altitude. Un jeton au sol suit le sol
  (monter sur l'estrade, en redescendre) ; un jeton en l'air garde son altitude, jamais sous la zone survolée ; un
  jeton au fond d'une fosse garde sa profondeur (lot 1). L'altitude demandée (flèches, MJ) est gardée, relevée au sol
  d'une zone si elle est plus basse. Un changement d'altitude d'un joueur ou du MJ sans placement libre passe par
  rpg-rules comme au lot 1 (escalade, vol) ; le placement libre du MJ et la création ne demandent rien au moteur. Les
  jetons au sol déjà posés sur une zone quand la carte du codex est copiée en prennent l'altitude. Limite : seuls le
  départ et l'arrivée comptent ; un trajet qui passe par-dessus une zone plus haute sans s'y arrêter ne paie pas
  l'escalade.
- **Chute (HA-10)** : une créature n'est `flying` que plus haut que le sol sous elle ; debout sur une estrade, elle ne
  tombe pas. L'action `fall` sans `landing_altitude_m` (chute qui suit un état, ou posée par le MJ) atterrit sur ce
  sol, jamais plus haut que la créature.
- Sans zone d'altitude ni hauteur de mur, tout fonctionne comme avant (sol à 0 partout, murs qui cachent à toute
  altitude).

## Rendu (lot 7, MV-11, MV-13, MV-28 ; DA lot 4, EX-DA-3, EX-DA-3b, EX-DA-5, CB-DA-1)

Code : `frontend/src/effects/fog.ts` (dans le bundle des effets `static/play/effects.js`, un seul PixiJS),
`frontend/src/effects/useFog.ts` et `frontend/src/effects/cells.ts`, branchés par `BattleMap.tsx`. Tests :
`tests/test_fog_browser.py`, `tests/test_fog_gm.py`, `tests/test_da_lot4_browser.py`.

- **Carte sans murs** (DA lot 4) : les mêmes nuages remplacent le masque noir du brouillard du lot 1 (zones révélées
  et zones toujours cachées du MJ), sur la carte d'exploration comme sur la battlemap. `cells.ts` en tire les cases
  (`0` hors des zones révélées ou dans une zone cachée, `2` ailleurs) ; ces rectangles ne sont pas secrets, ce qu'ils
  couvrent n'arrive pas au joueur (image masquée, jetons filtrés par le serveur). Le masque SVG et les zones `.fog`
  restent le repli si PixiJS ne démarre pas ou perd son contexte WebGL (`rpg-battlemap[clouds]` les cache une fois
  les nuages dessinés). Les nuages passent au-dessus des gabarits de zone, comme les masques du lot 1.

- Le navigateur ne fait que **dessiner** ce que le serveur lui a envoyé : `vision.cells` et `vision.light`. Rien de
  caché n'y arrive, le rendu ne peut donc rien révéler (le test inspecte la page : aucune créature hors de vue).
- Un calque WebGL au-dessus de l'image et de la grille, sous les jetons (le groupe sait toujours où sont ses
  personnages) : une texture d'un pixel par case, étirée avec un filtrage linéaire, donc des bords doux d'une case :
  - **nuages** opaques sur les cases non explorées : une nuit bleutée sous deux couches de nuages éclairés du coin
    haut gauche (gros moutonnements, voiles plus fins), qui dérivent à deux vitesses (volume) ;
  - **dissipation** : quand le groupe découvre des cases, leurs nuages s'éclaircissent en 1,4 s (à l'horloge, même
    sur un appareil lent ; immédiat si le mouvement réduit est demandé) ;
  - **hexagones fins** (EX-DA-3) : un anneau d'hexagones clairs borde la zone découverte, sur les cases découvertes
    voisines des nuages ; sur une région, ce sont les hexagones de la grille de la carte (DA lot 2) ;
  - **ligne de vue** (CB-DA-1, carte avec murs) : un trait clair suit le bord de ce que voient les personnages ;
  - **grisé** (nuit `#0b0c16` à 55 %) sur les cases explorées hors de vue ;
  - **ombres** : sur les cases vues, la pénombre (30 %) et l'obscurité (60 %) perçues ; les zones éclairées par une
    lumière restent claires, ce qui dessine les flaques de lumière.
- **Joueur et télé** : nuages opaques. **MJ** : son écran (WebSocket seulement) reçoit les cases du groupe
  (`vision.cells`, celles de la télé) et la vraie lumière de toute la carte (`vision.light`) ; nuages à 45 %, grisé à
  22 %, ombres atténuées, et une case « Nuages des joueurs » qui retire tout le calque (carte nue, réglage gardé par
  écran et par session : `localStorage` `rpg-table.vision.clouds.<session>`). Sans murs, la case retire aussi les
  hachures des zones cachées ; le panneau « Zones cachées » les liste toujours. Sur sa carte, les créatures que les
  joueurs ne reçoivent pas sont cerclées de violet en pointillés et annoncées « caché aux joueurs » (MJ-7), avec les
  règles du serveur : sous le brouillard du lot 1, puis, avec des murs, sur aucune case vue du groupe et repérées
  par personne (une silhouette n'est pas cachée). Les autres lectures du MJ (REST `/state` lu par le MJ IA et Claude MJ, historique, règles) ne les calculent
  pas : elles n'alourdissent ni la table ni le contexte d'un MJ IA. Un échec de ce calcul laisse la carte du MJ nue,
  sans toucher au statut de la vision.
- Une carte fermée (« Fermer la carte » du téléphone) rend son contexte WebGL tout de suite.
- **Silhouettes** des créatures repérées : jetons `perception: "spotted"` dessinés en silhouette par la carte
  (lot 3, CB-DA-4).
- L'apparence (couleurs, opacités, nuages) : constantes en tête de `fog.ts`.
- **Fluidité** (§7, EX-DA-5) : nuages animés sur la télé, la vue MJ et un PC (60 images/s visées) ou une tablette
  (30 i/s) ;
  **immobiles sur un téléphone** (pointeur tactile et écran de moins de 600 px), sur un appareil lent (≤ 2 cœurs ou
  ≤ 2 Go) et si le mouvement réduit est demandé (`canvas.vision-layer[data-tier]` : `full` ou `fixed`). Des nuages
  immobiles ne demandent aucune image : le calque coupe les écouteurs de PixiJS (événements de pointeur et
  ordonnanceur du ramasse-miettes) qui gardaient son ticker système à 60 i/s. Un appareil autre que `full` dessine à
  demi-résolution. Mesure continue des images/s
  (`canvas.vision-layer[data-fps]`) : deux secondes de suite sous 80 % de la cible et les nuages s'arrêtent (dessin à
  la demande seulement). Mesures sur le NAS, sans GPU (Chromium en rendu logiciel) : télé
  1920 × 1080 5 à 6 i/s avec les deux couches du lot 4, autant que la couche unique du lot 7, donc nuages immobiles ;
  téléphone : immobiles d'emblée. À mesurer sur la vraie télé au lot 9.

## MJ IA (lot 8, MV-29)

`GET /vision/party` (MCP `get_party_vision`) donne au MJ, pour chaque PJ de la carte, ce que reçoit son joueur : sa
lumière, les créatures vues (`seen`) ou en silhouette (`spotted`), avec `identified`, les portes connues, l'ambiance ; puis `creatures`,
chaque autre créature de la carte avec la meilleure perception du groupe (`perceived` : `seen`, `spotted` ou `null`),
que la relecture du MJ IA (rpg-gm-agents) utilise. Le MJ IA voit toute
la carte (`get_map_walls`) mais ne raconte que cela. Outils : `update_door`, `use_door`, `toggle_light`, `set_ambiance`.

## Mémoire d'exploration (MV-7, MV-10)

Après chaque changement d'état, chaque PJ public ajoute ce qu'il voit à sa mémoire (table `exploration` : campagne,
image de carte, personnage, cases en bits). Elle est gardée **d'une séance à l'autre** de la campagne. Un
redimensionnement de la carte repart d'une mémoire vide. `reveal` marque une zone explorée (la carte s'y affiche, jamais
les créatures) ; `reset` l'oublie (ce qui est en vue reste visible).

## Échec du calcul

Le calcul ne bloque jamais un tour : une erreur est journalisée (`vision_failed`), le changement est enregistré, le MJ
voit `vision.status: "failed"` et les joueurs gardent leur dernière vision (sans vision calculée : rien de neuf n'est
montré). Le statut revient à `ok` au calcul suivant réussi.

## Performance

`tests/test_vision.py` mesure, sur la carte de référence (60 × 60 cases, 500 murs, 20 jetons, 30 lumières dont les
torches des quatre héros, de nuit), le coût de la vision après un déplacement : éclairage, vue du jeton déplacé,
mémoire, vues de quatre joueurs et de la télé, comparé au même déplacement sans murs : quelques millisecondes de plus,
sous les 100 ms du CDC. L'éclairage est mis en cache par carte, ambiance et position des lumières.

Avec la hauteur (`tests/test_altitude_vision.py`) : sur la même carte, murs de 1 à 3 m ou sans hauteur, la première
vue depuis une nouvelle altitude (index des murs qu'elle ne survole pas) prend une vingtaine de millisecondes au plus ;
le déplacement d'un héros qui monte sur une estrade et en descend, recalculé pour quatre joueurs et la télé, avec des
jetons à plusieurs altitudes, reste sous les 100 ms (environ 50 ms mesurées sur le NAS).

## Migration

Tables additives `mapwalls`, `exploration`, `maplights` (lot 4) et `mapelevation` (hauteur, lot 3), créées si absentes au démarrage (même règle que
les zones) ; aucune donnée existante n'est modifiée. Champs de jeton `light`, `senses` et `through_walls` (lot 6)
facultatifs. Dépendance
`numpy`.
