# Effets visuels de combat : moteur d'effets, familles, style, filtrage par vision et réglages du MJ (lots 2 à 5)

Source : CDC « Effets visuels de combat » v1.0, validé le 02/12/2026, lot 2 : EV-1, EV-3 à EV-6, EV-13, §7 et §13 ;
lot 3 : EV-11 à EV-13, §13 (tests par rôle) et critère 2 du §14 (aucun secret trahi) ; lot 4 : EV-9 et EV-10
(association modifiée dans le Studio, style de l'univers) ; lot 5 : EV-7, §7 (accessibilité), §9 (préférence du MJ).
Licence des ressources et choix des bibliothèques : [visual-effects-assets.md](visual-effects-assets.md) (lot 0).

## Principe

Chaque action résolue par le moteur de règles déclenche son effet sur la battlemap, sans que personne ne le demande
(EV-5). Le MJ IA n'a aucun outil pour en jouer un.

1. `POST /resolve` (REST, et donc MCP `resolve_rules` ; pose et retrait d'état ; zones durables) applique la réponse de rpg-rules, qui porte `events[]`
   (rpg-rules, `docs/resolution-contract.md`, « Événements de combat », lot 1).
2. Après la diffusion de `rules.resolved`, une tâche de fond demande au codex l'effet de chaque élément de l'action, en
   **un** appel (`POST /universes/{slug}/visual-effects/resolve`, avec `campaign_ref`, jeton de service `codex:read`,
   2 s au plus). Si le codex est lent ou injoignable, chaque événement garde son effet générique.
3. La table calcule le **plan** (`rpg_table/visual_effects.py`) et diffuse l'événement éphémère `fx.played`.
4. Le navigateur affiche ce plan. Il ne décide de rien (EV-13).

Le tour n'attend jamais l'effet. Un effet manquant ou en erreur est ignoré, sans bloquer le tour (§7).

Pas d'effet pour une simulation (`apply: false`), une demande de dés (`roll_required`), un renvoi au MJ
(`gm_referral`) ni une réponse sans événement.

## `fx.played`

Événement éphémère, sans `seq` et jamais rejoué, mais avec son propre `event_id` : chaque écran ne le joue qu'une fois.

```json
{"v": 1, "type": "fx.played", "event_id": "…", "visibility": "public",
 "payload": {"resolution_id": "resolution/…", "cues": [
   {"family": "projectile", "theme": "fire", "color": "#ff6a1a", "size": "large", "style": "default", "start_ms": 0, "duration_ms": 450,
    "source": "token/…", "at": {"x": 8, "y": 4}},
   {"family": "zone_burst", "theme": "fire", "color": "#ff6a1a", "size": "large", "start_ms": 450, "duration_ms": 1100,
    "zone": {"shape": "sphere", "size_feet": 20, "width_feet": null, "origin": {"x": 8, "y": 4}, "direction": null,
             "feet_per_cell": 5}, "quake": true},
   {"family": "impact", "…": "…", "start_ms": 450, "target": "token/…", "shake": true},
   {"family": "death", "…": "…", "start_ms": 800, "target": "token/…"}]}}
```

- `family` : une famille d'EV-3, voir le tableau ci-dessous.
- `theme`, `color`, `size`, `style` : l'association du codex, telle que le Studio l'a peut-être modifiée, dans le style
  de l'univers (lot 4). `style` vaut `default`, `crystalline` ou `smoky` ; toute autre valeur devient `null`. Ils valent
  `null` sans association.
- `start_ms` et `duration_ms` : le moment et la durée de l'effet. Un effet se termine au plus tard à 2 s (`MAX_MS`), et
  toute la séquence d'une résolution aussi.
- `source`, `target` : des jetons ; une zone porte aussi la `source` qui l'a posée (le navigateur ne s'en sert pas). `at` : un point en cases. `zone` : la géométrie de zone donnée par rpg-rules.
- `condition` (avec `removed`) pour un état.
- `shake`, `quake`, `slow` : le ressenti d'EV-4 (voir plus bas).
- `clip` (lot 3, joueurs et télé seulement) : les cases d'une zone que cet écran voit, en segments `[x, y, longueur]`
  ligne par ligne, quand il n'en voit qu'une partie. Le navigateur ne dessine l'effet que là.

Au plus 40 effets par résolution.

## Familles (EV-3) et événements du moteur (EV-5)

| Famille | Événement de rpg-rules | Moment |
| --- | --- | --- |
| projectile | `spell_cast` ou `attack_resolved` dont l'élément est un projectile ; sort de zone lancé à distance (`range: feet`) vers l'origine de la zone | départ (0 ms) |
| rayon (`ray`) | `spell_cast` dont l'élément est un rayon ; zone en ligne (`zone_placed`, `shape: line`) | départ |
| explosion de zone (`zone_burst`) | `zone_placed` (sphère, cylindre, cube, cône) | arrivée (450 ms) |
| aura | `spell_cast` dont l'élément est une aura ; zone en émanation | arrivée |
| impact | `damage` (une fois par cible), avec tremblement du jeton | arrivée |
| soin (`healing`) | `healing` | arrivée |
| état (`condition`) | `condition_applied`, `condition_removed` (`removed: true`) | arrivée |
| coup critique (`critical`) | `attack_resolved` avec `critical: true`, avec ralenti bref et tremblement de l'écran | réaction (800 ms) |
| échec (`miss`) | `attack_resolved` avec `hit: false` | arrivée |
| mort (`death`) | `damage` avec `dropped_to_zero: true` | réaction |

Sans projectile ni rayon, tout le plan avance de 450 ms : l'arrivée part à 0 ms.

Un plan arrive toujours **après** la résolution (EV-6) : `roll.result`, puis `state.updated`, puis `rules.resolved`,
puis `fx.played`.

Le joueur et le MJ voient leurs dés dans le plateau de dés, un par un (environ 3,3 s chacun). Le plateau reçoit les
jets en premier. L'écran attend ensuite que le dernier jet soit révélé avant de jouer l'effet, 15 s au plus. Un effet
ne montre donc jamais un résultat avant les dés.

## Ce que chaque écran reçoit (EV-13)

Le plan est calculé par le serveur deux fois :

- **MJ** (`gm_payload`) : le plan complet.
- **Joueurs et télé** (`payload`) : le plan est calculé sur la réponse expurgée des états secrets (`redact`), puis
  filtré :
  - pas d'effet sur une créature du MJ ;
  - un tireur invisible ne trahit pas sa position : son projectile est retiré, mais l'impact sur la cible visible reste ;
  - une ligne, un cône ou une émanation d'une créature du MJ est retiré aussi : ils partent de sa case (lot 3) ;
  - si un jet de la résolution est resté au MJ (EV-12), pas de `critical` ni de `miss` ;
  - pas d'état secret, posé ou retiré, même si le même état est connu sur une autre créature (les événements nomment
    un état par son identifiant, pas par son instance).

Une résolution secrète du MJ (`visibility: gm`) ne produit qu'un `fx.played` réservé au MJ.

### Vision de chaque écran (lot 3, EV-11)

Ensuite, à la livraison, chaque écran qui n'est pas celui du MJ reçoit le plan filtré par ce que perçoivent ses
personnages (`visual_effects.perceived`, appelé par `state.conceal`), sur l'état courant projeté pour lui
([vision](vision.md)) : la vision de ses PJ pour un joueur, celle du groupe pour la télé (écran à distance, ou MJ en
vue télé). Une case compte si elle est **visible** (`vision.cells` vaut `2`) ; une case explorée hors de vue ne compte
pas. Sans murs, ce sont les cases que laisse le brouillard du MJ.

- Un effet qui vise une créature dont aucune case n'est vue n'est pas montré. Cela vaut aussi pour un PJ, que l'on
  envoie toujours : on ne voit pas ce qui lui arrive derrière un mur. Une créature repérée au bruit (silhouette hors de
  vue) n'a pas d'effet non plus.
- Une silhouette vue dans la pénombre (MV-12) montre l'impact, jamais l'état posé ou retiré : ses états ne sont pas
  envoyés.
- Un projectile ou un rayon dont le tireur n'est pas vu n'est pas montré. Une zone posée par un lanceur non vu perd sa
  source ; si elle part de lui (ligne, cône, émanation), elle n'est pas montrée du tout : son origine dirait où il se
  tient.
- Un projectile vers un point non vu (boule de feu lancée dans le noir) n'est pas montré.
- Une **zone** (explosion, aura, ligne) est découpée : le serveur calcule les cases où le navigateur la dessine
  (comme `zoneGeometry` d'`engine.ts`, avec la marge du clip et des particules). Toutes vues : l'effet part tel quel.
  Une partie seulement : il porte `clip`, et le navigateur le masque hors de ces cases (masque PixiJS, aussi au niveau
  `fixed`). Sa géométrie est alors **redessinée à partir des cases vues** : une ligne garde sa direction, réduite à sa
  partie vue ; toute autre zone devient une explosion centrée sur les cases vues. Aucune origine, aucune portée ne
  pointe vers la partie non vue. Aucune : il n'est pas montré, ni le tremblement d'écran qui va avec. Un `clip` illisible cache l'effet.
- S'il ne reste rien, l'écran ne reçoit **pas** `fx.played`, pas même un plan vide.
- Si le calcul de vision échoue, aucune case n'est vue : rien n'est montré.
- Le filtre lit l'état au moment de l'envoi (au plus 2 s après la résolution, le temps de demander l'association au
  codex). Une créature partie entre-temps n'a pas d'effet : l'erreur va toujours vers moins montrer.

### Jets cachés (EV-12)

Un jet caché ne produit aucun effet qui en trahirait le résultat :

- un jet secret du MJ ou un jet demandé à difficulté cachée ([jets cachés](hidden-rolls.md)) ne résout aucune action :
  il ne produit aucun effet, pour personne ;
- une résolution du MJ en secret tire ses dés en secret, et son plan (coup critique, échec, impact, état) ne part
  qu'au MJ ;
- si un jet d'une résolution publique restait au MJ, le plan des joueurs perdrait `critical` et `miss`. Ce cas ne se
  présente pas aujourd'hui : tous les dés d'une résolution ont la visibilité de la résolution.

## Rendu (EV-1, `frontend/src/effects/engine.ts`)

- **PixiJS v8**, dans son propre paquet `static/play/effects.js` (environ 580 Ko). Il n'est téléchargé qu'au premier
  effet ; `app.js` ne gagne que 2 Ko. Le calque est un `<canvas class="fx-layer">` posé sur le plateau de la
  battlemap (`fxHost()` de `static/battlemap.js`). Il suit donc le zoom et le déplacement de la carte et ne capte aucun
  clic. Le moteur s'arrête dès qu'aucun effet n'est en cours, et celui d'une carte fermée (« Voir la carte » du téléphone) rend son contexte WebGL.
- **JB2A gratuit** : 20 clips WebM (7 Mo) dans `static/fx/jb2a/`, choisis par famille et par thème (feu, foudre,
  physique, valeur par défaut), avec `LICENSE-JB2A.txt`. Ils sont lus comme texture vidéo, mise à jour à chaque nouvelle image de la vidéo (`requestVideoFrameCallback`).
  Au plus 4 clips jouent en même temps : l'explosion, le projectile et le coup critique passent avant les impacts.
  Un clip qui ne démarre pas en 350 ms est abandonné.
- **Particules** : un `ParticleContainer` par effet, avec une seule texture générée. Elles sont toujours présentes,
  avec ou sans clip.
- **Sécurité** : `pixi.js/unsafe-eval` remplace `new Function`, donc la CSP des pages de jeu reste sans
  `unsafe-eval`. `media-src` accepte `data:` pour la petite vidéo de test que PixiJS lit afin de savoir comment le
  navigateur gère la transparence.

### Style de l'univers (lot 4, EV-10)

Le codex applique la partie « effets » de la direction artistique de l'univers : il ajuste les couleurs (`color`) et
indique le rendu (`style`). Le moteur choisit alors l'aspect des particules :

| `style` | Particules |
| --- | --- |
| `default` ou `null` | points lumineux ajoutés à la lumière (rendu du lot 2) |
| `crystalline` (glacé et cristallin) | éclats à quatre branches qui scintillent, ajoutés à la lumière |
| `smoky` (sombre et fumeux) | volutes larges et pâles, en mélange normal : elles couvrent la carte, montent et s'étalent |

Le nombre de particules ne change pas, ni la durée. Les clips JB2A ne sont pas recolorés, sauf l'aura (clip blanc
teinté). Le niveau `fixed` garde son anneau fixe, à la couleur du style.

Une association modifiée dans le Studio du codex (EV-9) s'applique dès l'action suivante : la table redemande
l'association à chaque résolution, sans cache.

### Ressenti (EV-4)

Sur un impact, le jeton tremble (`.token.hit`). Sur une explosion ou un coup critique, l'écran tremble (`quake`,
avec la propriété CSS `translate` : le zoom et le déplacement de la carte ne bougent pas). Un coup critique déclenche
aussi un ralenti de 380 ms.

Le joueur et le MJ peuvent couper ce ressenti dans le menu « Effets » : « Tremblements et ralentis à l'impact »,
actif par défaut et mémorisé dans `localStorage`. « Animations de jeu » coupe tous les effets.

La télé n'a pas de menu. Elle joue le ressenti, sauf avec `prefers-reduced-motion` (niveau `fixed`) ou quand le MJ
réduit les animations de la table (lot 5, ci-dessous).

### Appareils et images par seconde (§7)

| Niveau | Quand | Rendu | Cible |
| --- | --- | --- | --- |
| `full` | télé, PC (Chromium, Firefox) | clips JB2A et particules | 60 i/s |
| `lite` | téléphone (pointeur tactile, petit écran), Safari et iPhone (pas de VP9 transparent), appareil lent (2 cœurs ou 2 Go au plus) | particules seules, deux fois moins nombreuses | 30 i/s sur téléphone (`maxFPS`), 60 sinon |
| `fixed` | `prefers-reduced-motion`, ou appareil qui ne suit pas | anneau fixe qui s'efface, sans tremblement ni ralenti | — |

Le moteur mesure les images par seconde tant qu'un effet joue. Après **deux** secondes de suite sous 80 % de la
cible, il passe au niveau suivant (`full` → `lite` → `fixed`). Une seule seconde lente, par exemple au démarrage d'un
décodeur vidéo, ne suffit pas.

## Réglages du MJ et animations réduites (lot 5)

### Pour la séance (EV-7)

Le MJ humain règle les effets de toute la table dans son menu « Effets », section « Pour toute la table (séance) ».
Le réglage vit dans l'état de la séance, `state.effects = {"enabled": true, "reduced": false}` par défaut :

- **Effets visuels de combat** (`enabled`) : coupés, le serveur ne calcule plus aucun plan et n'envoie plus
  `fx.played`, à aucun écran (EV-13). Le codex n'est même pas appelé. La résolution répond comme avant.
- **Animations réduites pour tous, télé comprise** (`reduced`) : chaque écran joue les effets au niveau `fixed`.
- **Rejouer le dernier effet** : le serveur renvoie le dernier effet de la séance en `fx.played`, avec un nouvel
  `event_id` et `replay: true`. Le plan des joueurs est refiltré sur ce qu'ils voient au moment du rejeu : une
  créature cachée depuis n'y est plus nommée. La vision de chaque écran s'applique de nouveau à la livraison. Une
  résolution secrète du MJ n'est rejouée qu'au MJ. Le dernier effet est gardé en mémoire du service : après un
  redémarrage, il n'y a plus rien à rejouer (404). Effets coupés, séance en pause ou terminée : 409. Le rejeu n'a pas
  d'`operation_id` : une commande renvoyée après un accusé perdu rejoue une seconde fois, ce qui est sans
  conséquence sur la partie.
- Un effet dont le plan était en cours de calcul au moment de la coupure n'est pas envoyé.

Commandes : `PATCH /api/v1/sessions/{id}/effects` (`operation_id`, `expected_version`, `enabled` et/ou `reduced`)
ou `effects.set` en WebSocket ; `POST /api/v1/sessions/{id}/effects/replay` ou `effects.replay`. Elles sont
réservées au MJ humain (et à l'hôte d'une table au MJ IA) : un joueur reçoit 403, et un jeton de service aussi.
Le MJ IA ne commande donc aucun effet (EV-5), et n'a pas d'outil MCP pour le faire. Un `PUT /state` qui ne redit
pas `effects` les garde, comme le mode et le brouillard ; celui d'un jeton de service les garde toujours.

Hypothèse : « la préférence du MJ » (§9) est celle de la séance, comme le dit EV-7. Elle n'est pas reportée
d'une séance à l'autre.

### Réduire les animations (§7, accessibilité)

Chaque joueur et le MJ ont aussi, pour leur seul écran, « Réduire les animations (flashs, tremblements) », mémorisé
dans `localStorage` (`rpg-table.fx.reduced`). L'option du MJ pour la table et celle de l'écran s'additionnent.
Animations réduites :

- le moteur joue chaque effet au niveau `fixed` (anneau fixe qui s'efface) : ni clip JB2A, ni particules, ni
  tremblement du jeton ou de l'écran, ni ralenti ;
- les animations de la carte s'arrêtent aussi : tremblement du jeton touché, glissement des jetons ;
- le niveau de l'appareil ne change pas : sans l'option, les clips reviennent ;
- les animations CSS de l'écran (`.fx`) s'arrêtent, comme avec `prefers-reduced-motion`.

Les appareils lents restent gérés par le lot 2 (niveaux `lite` et `fixed`, allègement automatique).

## Crédits

Le menu « Effets » du joueur et du MJ affiche « Animations : JB2A (CC BY-NC-SA 4.0) », avec un lien vers
`/static/fx/jb2a/LICENSE-JB2A.txt`. Ce fichier donne l'auteur, la licence, le commit source et la liste des fichiers,
non modifiés. La télé affiche ce crédit sous sa carte.

## Tests (§13)

- `tests/test_visual_effects_vision.py` (lot 3, vrai hub, carte coupée par un mur) :
  - une explosion n'est dessinée que sur les cases vues (`clip`), ou pas du tout ; la géométrie envoyée ne sort pas
    des cases vues ; une zone partie d'un lanceur non vu n'est pas montrée, ni celle d'une créature du MJ (WebSocket) ;
  - créature ou point hors de vue, PJ derrière un mur, silhouette sans état, brouillard du MJ, vision en échec ;
  - par rôle, en WebSocket : Alice et Bob reçoivent chacun leur côté de l'explosion, la télé tout le groupe, le MJ
    tout, et la vue « Voir la carte » de Bob garde les yeux de son personnage ; un écran à qui il ne reste rien ne
    reçoit pas `fx.played` ;
  - jets cachés : un jet secret et une résolution secrète du MJ (coup critique, échec) ne donnent rien au joueur, à la
    télé ni à l'autre joueur ; le MJ reçoit tout.

- `tests/test_visual_effects.py` :
  - chaque famille se déclenche sur son événement ;
  - l'ordre et la durée du plan (2 s au plus) ;
  - le codex injoignable ou un élément inconnu ;
  - le filtrage des joueurs (jeton du MJ, tireur caché, jet caché, état caché) ;
  - un état secret qui finit n'est pas montré, même connu sur un autre jeton (vrai hub) ;
  - avec le vrai hub et WebSocket : `fx.played` arrive après `rules.resolved`, filtré pour le joueur et complet pour
    le MJ ; résolution secrète, simulation et renvoi sans effet ;
  - l'appel au codex : `POST`, chemin, `campaign_ref`, jeton en lecture ;
  - lot 4 : le style de l'univers suit chaque effet ; une association modifiée dans le Studio change l'effet de
    l'action suivante (vrai hub et WebSocket).
- `tests/test_visual_effects_browser.py` (Chromium, page servie avec la CSP des pages de jeu) :
  - chaque famille se joue sur la carte, avec des clips JB2A et les tremblements, et tout est fini en 2 s ;
  - clips introuvables, indices invalides et mouvement réduit ;
  - lot 3 : une explosion découpée ne dessine rien hors de ses cases (niveaux `full` et `fixed`) ; un `clip`
    illisible cache l'effet ;
  - lot 4 : le même sort en style glacé puis fumeux se joue avec d'autres particules ;
  - **images par seconde** pendant 8 s de combat chargé, sur une télé 1920 × 1080 et sur un téléphone 390 × 844 tactile.
    La CI n'a pas de GPU (rendu logiciel SwiftShader) : le test vérifie que le moteur se stabilise à au moins 75 % de
    la cible. Les mesures sont écrites dans le résumé de l'exécution GitHub Actions.

Mesures locales du 12/12/2026, sur le NAS (4 cœurs, charge 3 à 5, sans GPU : rendu logiciel SwiftShader). Chaque
mesure couvre 8 à 14 salves de boule de feu, flèche critique et poison, une toutes les 600 ms. « Page » compte les
`requestAnimationFrame` de la page, « moteur » les images mesurées par le moteur.

| Écran et niveau imposé | Page (i/s) | Moteur (i/s) |
| --- | --- | --- |
| Télé 1920 × 1080, `full` | 6 à 7 | 4 à 5 : l'envoi des vidéos au GPU est logiciel ici |
| Télé, `lite` | 36 à 37 | 39 à 45 |
| Télé, `fixed` | 51 à 53 | 45 à 55 |
| Téléphone 390 × 844, `lite` (30 i/s) | — | 28 à 30 |

Avec l'allègement automatique, la télé passe de `full` à `fixed` et s'y stabilise à 50 i/s. Le test exige 75 % de
la cible. Sans GPU, les clips JB2A ne tiennent donc pas : leur mesure sur la vraie télé, qui a un GPU, revient au
lot 6 du CDC (recette : combat complet, appareil lent).

Correctif lié : une `VideoSource` de PixiJS 8.23 détruite pendant la lecture restait sur le ticker partagé, et chaque
clip ralentissait toutes les images suivantes. Le moteur coupe donc `autoUpdate` avant de détruire la source.

Lot 5 :

- `tests/test_visual_effects_settings.py` (vrai hub et WebSocket) : réglages par défaut et diffusés à chaque écran ;
  joueur et MJ IA refusés ; effets coupés sans `fx.played` ni appel au codex, tour résolu ; rejeu filtré, nouvel
  `event_id`, 404 sans effet, 409 effets coupés ; rejeu d'une résolution secrète au MJ seul ; `PUT /state` garde
  les réglages.
- `tests/test_visual_effects_settings_browser.py` (Chromium) : moteur en animations réduites sur une télé `full`
  (aucun clip, tremblement ni ralenti, puis retour des clips) ; panneau du MJ (coupure, animations réduites, rejeu) ;
  la télé ne demande aucun clip quand le MJ réduit les animations ; option du joueur sur téléphone.

## Limites et suite

- Lot 3 : la découpe suit les cases où le navigateur dessine la zone, pas la géométrie exacte de rpg-rules, que les
  événements ne donnent pas case par case. Une zone vue en partie dévoile donc son étendue sur les cases vues, jamais
  au-delà.
- Lot 6 : passage de la démo de recette et liste de contrôle (PRS-14), mesure sur la vraie télé.
