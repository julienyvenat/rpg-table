# Effets visuels de combat : moteur d'effets et familles (lot 2)

Source : CDC « Effets visuels de combat » v1.0, validé le 02/12/2026, lot 2 : EV-1, EV-3 à EV-6, EV-13, §7 et §13.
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
   {"family": "projectile", "theme": "fire", "color": "#ff6a1a", "size": "large", "start_ms": 0, "duration_ms": 450,
    "source": "token/…", "at": {"x": 8, "y": 4}},
   {"family": "zone_burst", "theme": "fire", "color": "#ff6a1a", "size": "large", "start_ms": 450, "duration_ms": 1100,
    "zone": {"shape": "sphere", "size_feet": 20, "width_feet": null, "origin": {"x": 8, "y": 4}, "direction": null,
             "feet_per_cell": 5}, "quake": true},
   {"family": "impact", "…": "…", "start_ms": 450, "target": "token/…", "shake": true},
   {"family": "death", "…": "…", "start_ms": 800, "target": "token/…"}]}}
```

- `family` : une famille d'EV-3, voir le tableau ci-dessous.
- `theme`, `color`, `size` : l'association du codex. Ils valent `null` sans association.
- `start_ms` et `duration_ms` : le moment et la durée de l'effet. Un effet se termine au plus tard à 2 s (`MAX_MS`), et
  toute la séquence d'une résolution aussi.
- `source`, `target` : des jetons. `at` : un point en cases. `zone` : la géométrie de zone donnée par rpg-rules.
- `condition` (avec `removed`) pour un état.
- `shake`, `quake`, `slow` : le ressenti d'EV-4 (voir plus bas).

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
puis `fx.played`. Le joueur et le MJ voient leurs dés dans le plateau de dés ; leurs écrans attendent qu'ils soient
révélés avant de jouer l'effet (4 s au plus). Un effet ne montre donc jamais un résultat avant les dés.

## Ce que chaque écran reçoit (EV-13)

Le plan est calculé par le serveur deux fois :

- **MJ** (`gm_payload`) : le plan complet.
- **Joueurs et télé** (`payload`) : le plan est calculé sur la réponse expurgée des états secrets (`redact`), puis
  filtré :
  - pas d'effet sur une créature du MJ ;
  - un tireur invisible ne trahit pas sa position : son projectile est retiré, mais l'impact sur la cible visible reste ;
  - si un jet de la résolution est resté au MJ (EV-12), pas de `critical` ni de `miss` ;
  - pas d'état `hidden`.

Ensuite, à la livraison, la projection par vision de chaque écran (murs, MV-27) retire tout effet qui vise une
créature que cet écran ne perçoit pas, et efface toute source invisible. Une résolution secrète du MJ
(`visibility: gm`) ne produit qu'un `fx.played` réservé au MJ.

Le lot 3 du CDC affinera ce filtrage : partie visible d'une zone (EV-11), tests par rôle des jets cachés.

## Rendu (EV-1, `frontend/src/effects/engine.ts`)

- **PixiJS v8**, dans son propre paquet `static/play/effects.js` (environ 580 Ko). Il n'est téléchargé qu'au premier
  effet ; `app.js` ne gagne que 2 Ko. Le calque est un `<canvas class="fx-layer">` posé sur le plateau de la
  battlemap (`fxHost()` de `static/battlemap.js`). Il suit donc le zoom et le déplacement de la carte et ne capte aucun
  clic. Le moteur s'arrête dès qu'aucun effet n'est en cours.
- **JB2A gratuit** : 20 clips WebM (7 Mo) dans `static/fx/jb2a/`, choisis par famille et par thème (feu, foudre,
  physique, valeur par défaut), avec `LICENSE-JB2A.txt`. Ils sont lus comme texture vidéo et mis à jour à 30 i/s.
  Au plus 4 clips jouent en même temps : l'explosion, le projectile et le coup critique passent avant les impacts.
  Un clip qui ne démarre pas en 350 ms est abandonné.
- **Particules** : un `ParticleContainer` par effet, avec une seule texture générée. Elles sont toujours présentes,
  avec ou sans clip.
- **Sécurité** : `pixi.js/unsafe-eval` remplace `new Function`, donc la CSP des pages de jeu reste sans
  `unsafe-eval`. `media-src` accepte `data:` pour la petite vidéo de test que PixiJS lit afin de savoir comment le
  navigateur gère la transparence.

### Ressenti (EV-4)

Sur un impact, le jeton tremble (`.token.hit`). Sur une explosion ou un coup critique, l'écran tremble (`quake`,
avec la propriété CSS `translate` : le zoom et le déplacement de la carte ne bougent pas). Un coup critique déclenche
aussi un ralenti de 380 ms.

Le joueur et le MJ peuvent couper ce ressenti dans le menu « Effets » : « Tremblements et ralentis à l'impact »,
actif par défaut et mémorisé dans `localStorage`. « Animations de jeu » coupe tous les effets. La télé joue toujours
le ressenti ; les réglages du MJ pour la séance (EV-7) relèvent du lot 5.

### Appareils et images par seconde (§7)

| Niveau | Quand | Rendu | Cible |
| --- | --- | --- | --- |
| `full` | télé, PC (Chromium, Firefox) | clips JB2A et particules | 60 i/s |
| `lite` | téléphone (pointeur tactile, petit écran), Safari et iPhone (pas de VP9 transparent), appareil lent (2 cœurs ou 2 Go au plus) | particules seules, deux fois moins nombreuses | 30 i/s sur téléphone (`maxFPS`), 60 sinon |
| `fixed` | `prefers-reduced-motion`, ou appareil qui ne suit pas | anneau fixe qui s'efface, sans tremblement ni ralenti | — |

Le moteur mesure les images par seconde tant qu'un effet joue. Après **deux** secondes de suite sous 80 % de la
cible, il passe au niveau suivant (`full` → `lite` → `fixed`). Une seule seconde lente, par exemple au démarrage d'un
décodeur vidéo, ne suffit pas.

## Crédits

Le menu « Effets » du joueur et du MJ affiche « Animations : JB2A (CC BY-NC-SA 4.0) », avec un lien vers
`/static/fx/jb2a/LICENSE-JB2A.txt`. Ce fichier donne l'auteur, la licence, le commit source et la liste des fichiers,
non modifiés. La télé n'a pas de menu : le crédit y reste accessible par ce fichier, servi à côté des clips.

## Tests (§13)

- `tests/test_visual_effects.py` :
  - chaque famille se déclenche sur son événement ;
  - l'ordre et la durée du plan (2 s au plus) ;
  - le codex injoignable ou un élément inconnu ;
  - le filtrage des joueurs (jeton du MJ, tireur caché, jet caché, état caché) ;
  - avec le vrai hub et WebSocket : `fx.played` arrive après `rules.resolved`, filtré pour le joueur et complet pour
    le MJ ; résolution secrète, simulation et renvoi sans effet ;
  - l'appel au codex : `POST`, chemin, `campaign_ref`, jeton en lecture.
- `tests/test_visual_effects_browser.py` (Chromium, page servie avec la CSP des pages de jeu) :
  - chaque famille se joue sur la carte, avec des clips JB2A et les tremblements, et tout est fini en 2 s ;
  - clips introuvables, indices invalides et mouvement réduit ;
  - **images par seconde** pendant 8 s de combat chargé, sur une télé 1920 × 1080 et sur un téléphone 390 × 844 tactile.
    La CI n'a pas de GPU (rendu logiciel SwiftShader) : le test vérifie que le moteur se stabilise à au moins 75 % de
    la cible. Les mesures sont écrites dans le résumé de l'exécution GitHub Actions.

Mesures locales du 12/12/2026, sur le NAS chargé (4 cœurs, charge 4 à 5, sans GPU), avec 14 salves de boule de feu,
flèche critique et poison, une toutes les 600 ms :

| Écran | Niveau | i/s | Plus bas |
| --- | --- | --- | --- |
| Télé, `full` | clips et particules | 37 | 3 (démarrage des décodeurs) |
| Télé, `lite` | particules | 40 | 27 |
| Télé, `fixed` | anneaux | 45 à 49 | — |
| Téléphone, `lite` | particules, 30 i/s | 28 à 29 | 22 |

Sur cette machine, la télé passe donc de `full` à `fixed`. Il reste à mesurer sur la vraie télé, avec un GPU, au lot 6
du CDC (recette : combat complet, appareil lent).

## Limites et suite

- Lot 3 : partie visible d'une zone (EV-11), tests par rôle des jets cachés (EV-12).
- Lot 4 : association modifiée dans le Studio (EV-9), style de l'univers (EV-10). Les clips ne sont pas recolorés,
  sauf l'aura (clip blanc teinté à la couleur du thème).
- Lot 5 : couper ou rejouer les effets pour la séance (EV-7), réglages du MJ.
- Lot 6 : passage de la démo de recette et liste de contrôle (PRS-14), mesure sur la vraie télé.
