# Effets visuels : JB2A ou Effekseer (EV-2b)

CDC Effets visuels de combat v1.1, lot 0, EV-2b : Effekseer (EffekseerForWebGL, MIT) est une bibliothèque candidate, en
plus ou à la place de JB2A. Un prototype de trois effets (boule de feu, soin, coup critique) avec chaque bibliothèque
les départage sur trois critères : rendu sur la télé, fluidité, licence. Les particules PixiJS restent le repli.

Le choix des lots 0 et 2 (JB2A gratuit et particules PixiJS, [visual-effects-assets.md](visual-effects-assets.md)) était
déjà documenté et justifié : ce lot ajoute le prototype Effekseer et la comparaison.

**Décision : JB2A reste la bibliothèque des effets, avec les particules en repli. Effekseer n'est pas adopté.** Il gagne
nettement sur la licence (MIT et CC0, usage commercial permis), mais pas sur le rendu : ses effets sont faits pour une
vue de côté en 3D, et chacun demande à être réorienté, mis à l'échelle et vérifié sur la battlemap vue de dessus. Sans
GPU, il n'est pas plus fluide. Il faudrait aussi assouplir la politique de sécurité de la table (WebAssembly). Rien ne
change dans la table. Si JDR 4.0 devenait commercial (JB2A interdit l'usage commercial), Effekseer serait le premier
remplaçant à étudier, avant les particules seules (voir « Si la licence de JB2A ne convenait plus »).

## Prototype

`scripts/proto-effekseer/` : `proto.py` joue les trois effets sur la vraie battlemap de la table, en vue télé
1920 × 1080, avec le moteur d'effets livré (`/static/play/effects.js`) et la politique de sécurité de la table :

- `jb2a` : le moteur tel qu'il est livré (clips JB2A et particules) ;
- `effekseer` : les mêmes particules, et Effekseer à la place des clips JB2A (`layer.js`, dans le contexte WebGL de
  PixiJS) ;
- `particules` : les particules seules, le repli d'EV-2.

Les effets viennent du vrai plan du serveur (`rpg_table.visual_effects.plan`), sur les événements des tests des lots 1
et 2 : boule de feu (projectile, explosion de zone de 20 pieds, deux impacts), soin, flèche en coup critique
(projectile, impact, coup critique). Effekseer remplace les clips de l'explosion, du soin et du coup critique ; le
projectile et les impacts restent en particules.

```
.venv/bin/python scripts/proto-effekseer/proto.py [--headed] [--repeat 3] [--library effekseer] [--table-csp]
```

Le runtime EffekseerForWebGL 1.80.8 (MIT, publié le 30/10/2026 avec Effekseer 1.80.8) est téléchargé par `proto.py`,
contrôlé par son empreinte SHA-256, et jamais versionné. Les effets d'Effekseer viennent des exemples livrés avec son
éditeur, sous licence CC0 (`effets/readme-samples-effekseer.txt`), convertis au format du runtime par l'éditeur Linux
1.80.8 (`Effekseer -cui -in X.efkproj -o X.efkefc`) : `FireBall` (Pierre), `MagicHeal2` (NextSoft), `hit_eff`
(AndrewFM).

Mesures : NAS Intel i3-7100T, Chromium sans tête, rendu WebGL par SwiftShader (sans GPU), le 21/12/2026. Captures :
[boule de feu](proofs/effets-ev2b/boule-de-feu.jpg), [soin](proofs/effets-ev2b/soin.jpg),
[coup critique](proofs/effets-ev2b/coup-critique.jpg) (une ligne par bibliothèque, à 0,4, 0,9 et 1,4 s).

## 1. Rendu sur la télé

- **JB2A** est fait pour une battlemap vue de dessus : les clips se posent tels quels sur la zone ou le jeton. La boule
  de feu est la plus spectaculaire des trois. Limites connues : une couleur par clip (teinte au rendu), une résolution
  fixe (400 à 800 px, un peu flou sur une grande zone), et pas de lecture sur Safari (VP9 avec transparence).
- **Effekseer** calcule ses particules à chaque image : net à toute taille, recolorable au rendu (style de l'univers,
  EV-10). Mais ses exemples sont faits pour une scène 3D vue de côté. Sur la battlemap :
  - une caméra qui regarde droit vers le bas rend ses sprites par la tranche (le coup critique disparaît) : le
    prototype regarde de face et couche au sol, effet par effet, ceux qui sont faits pour le sol (boule de feu, soin) ;
  - chaque effet demande son échelle et son centrage (le centre de la boule de feu est décalé vers le haut) ;
  - un reflet de la boule de feu, fait pour une vue de côté, barre la zone d'un trait horizontal vu de dessus ;
  - le catalogue est petit (95 exemples livrés avec l'éditeur, peu adaptés au combat de JdR), contre environ 2 140 animations
    JB2A gratuites : les effets manquants seraient à créer dans l'éditeur d'Effekseer.
- **Particules seules** : lisibles mais pauvres, c'est le repli.

Avantage JB2A.

## 2. Fluidité

Images par seconde pendant l'effet (médiane de 3 lectures), deux lancements complets :

| effet | JB2A | Effekseer | particules |
|---|---|---|---|
| boule de feu | 10 à 19 i/s | 13 à 16 i/s | 35 à 54 i/s |
| soin | 47 à 58 i/s | 49 i/s | 52 à 55 i/s |
| coup critique | 28 à 33 i/s | 42 à 53 i/s | 49 à 55 i/s |

Sans GPU, aucune bibliothèque ne tient 60 i/s sur la boule de feu, et l'écart entre JB2A et Effekseer reste dans le
bruit de la machine (autres services du NAS). Lors des essais d'échelle, la boule de feu d'Effekseer est descendue à
2 i/s : elle dessine jusqu'à 800 grandes particules de feu et de fumée, sur une zone de 20 pieds. Effekseer est plus
léger sur les petits effets (pas de vidéo à décoder). Ces chiffres ne disent rien de la télé, qui a un GPU :
`--headed` rejoue le prototype dans une fenêtre visible, sur une machine qui en a un.

| | JB2A | Effekseer |
|---|---|---|
| téléchargé pour ces 3 effets | 1 762 Ko (7 clips, chargés à la demande) | 2 146 Ko, dont 1 535 Ko de runtime |
| prêt à jouer | au premier effet | 290 à 490 ms au chargement (WebAssembly et 3 effets) |

Égalité sans GPU ; à mesurer sur la télé si Effekseer revenait un jour.

## 3. Licence

| | JB2A gratuit | Effekseer |
|---|---|---|
| bibliothèque | (lecture vidéo de PixiJS, MIT) | runtime EffekseerForWebGL, MIT |
| effets | CC BY-NC-SA 4.0 : crédit, pas d'usage commercial, partage à l'identique des fichiers modifiés | exemples CC0 (crédit apprécié, pas exigé) ; effets créés par nous : à nous |
| outil de création | aucun (clips tout faits) | éditeur Effekseer, MIT (Windows, macOS, Linux) |

Avantage net Effekseer : aucune restriction d'usage. Pour JDR 4.0, plateforme privée et non commerciale, la licence de
JB2A convient ([visual-effects-assets.md](visual-effects-assets.md)).

## Intégration à la table

Ce que le prototype a demandé pour dessiner Effekseer dans le calque d'effets de la table (`layer.js`) :

- **Politique de sécurité.** Le runtime est en WebAssembly ; la table n'autorise que `script-src 'self'`, et le navigateur
  refuse de compiler le module (`--table-csp` le montre). Il faudrait ajouter `'wasm-unsafe-eval'`, ou prendre la
  version asm.js du runtime (2,5 Mo au lieu de 1,5).
- **Contexte WebGL partagé.** Effekseer dessine dans le contexte de PixiJS v8 (`renderer.gl`), juste après son rendu
  (priorité `UTILITY` du ticker), puis `renderer.resetState()`. Le moteur d'effets doit rester en WebGL : Effekseer ne
  connaît pas WebGPU (son successeur EffekseerForWeb, si).
- **Calque transparent.** Effekseer est fait pour dessiner sur une scène opaque. Ses mélanges additifs ajoutent aussi de
  l'alpha : sur le calque transparent de la table, le fond noir de ses textures apparaissait en carré sombre. Le
  prototype intercepte `blendFunc` pendant le dessin pour que les mélanges additifs n'ajoutent que de la lumière.
- **Durée.** Les effets d'exemple durent jusqu'à 5 s (boule de feu) ; la couche arrête leurs émetteurs à la durée
  prévue par le serveur et coupe tout à 2 s (§7).
- **Captures sans GPU.** Sous SwiftShader, une capture de la seule battlemap, ou une seconde capture pendant la même
  lecture, peut manquer une image lente d'Effekseer, qui est pourtant dans le canvas : `proto.py` capture l'écran
  entier, une fois par lecture. À garder en tête pour un futur test navigateur.

## Si la licence de JB2A ne convenait plus

Si JDR 4.0 devenait commercial, les clips JB2A devraient être retirés. Avant de passer aux particules seules, Effekseer
serait le remplaçant à étudier, avec ce prototype pour point de départ : créer dans son éditeur des effets pensés pour
une vue de dessus (pas d'axe vertical, pas de reflet de côté), autoriser `'wasm-unsafe-eval'`, mesurer la fluidité sur
la télé, puis reprendre `layer.js` dans le moteur d'effets (même plan, mêmes familles, mêmes filtres de vision).
