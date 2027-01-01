# Cartes de combat en 3D à la table (CDC « Décors et cartes de combat en 3D », lot 2)

Le codex reçoit le paquet d'une carte 3D (`rpg-codex/docs/maps-3d.md`, contrat `rpg-platform/docs/paquet-carte-3d.md`) : une
image complète par ambiance (décor fixe) et, par élément mobile, un petit calque par état. La table les affiche sans rien
calculer en 3D (DC-2). Une carte 2D ne change pas (DC-1).

## Mise en place

`PUT /walls` (ou WS `walls.update`) avec `source: "codex:map/<slug>"` copie aussi la description 3D de la carte : ambiances,
calques, empreintes sha256 (table `map_scene3d`, additive, créée au démarrage comme les autres tables de vision ; aucun
fichier n'est copié). Une carte 2D retire la scène de la carte courante. Le codex reste la source des fichiers : la table les
lit avec son jeton de service, vérifie leur sha256 et les sert rôle par rôle.

## Ce que reçoit chaque écran : `state.scene3d`

```json
{"ambiance": "nuit", "layers": [{"element": "door:gate", "state": "closed", "bbox": [0.49, 0.41, 0.51, 0.59]}]}
```

- **Ambiance (DC-4)** : celle de la lumière de la table, donc le choix du MJ (`POST /ambiance`) sinon l'horloge de la partie :
  `day` → `jour`, `dusk` → `crepuscule`, `night` → `nuit`, `underground` → `souterrain` ; une ambiance absente du paquet montre
  la première (celle par défaut), le souterrain absent montre la nuit. Le changement part avec le `state.updated` de l'horloge
  ou du choix du MJ : l'image suivante est demandée tout de suite. L'éclairage dynamique (torches, sorts, vision) reste
  calculé par la table par-dessus (`vision.light`, DC-6).
- **Calques (DC-5)** : un par élément, dans son état. Une porte suit son mur (`open` si le mur est ouvert, sinon `closed` :
  une porte verrouillée se montre fermée) ; un élément mobile (`prop:<id>`) suit l'état que le MJ lui donne
  (`POST /scene3d/props`, WS `scene3d.prop`, `{operation_id, expected_version, element, state}`) ; un élément du MJ
  (`gm:<id>`) est montré tel quel. Quand l'état change, seul le calque change : un message porte des noms et des emprises,
  jamais une image, et le navigateur ne redemande que le calque, pas l'image de la carte.
- **Joueur (DC-18 à DC-20)** : jamais un calque MJ (piège, trésor, ennemi), jamais la scène 3D ni le rendu de contrôle
  (la table ne les lit pas), jamais un chemin, une empreinte ni les champs `visibility` et `secret`. Une porte que le
  joueur ne connaît pas (secrète avant sa découverte) n'a pas de calque : le calque « découvert » part avec la découverte
  (`door.update` `discovered`). Une porte hors de vue mais déjà explorée se montre fermée, un élément mobile hors de vue
  dans son état de départ ; ce qui n'a jamais été vu, et ce qui est sous un brouillard du MJ, n'est pas envoyé.
- **MJ** : tous les calques, avec `visibility` et `secret`.
- Les écrans sans carte 3D n'ont pas de clé `scene3d`.

## Fichiers

- `GET /sessions/{id}/scene3d/base?ambiance=<nom>[&view=tv]` : l'image de l'ambiance (un joueur la reçoit avec les cases non
  explorées noircies dans les octets, comme une carte 2D).
- `GET /sessions/{id}/scene3d/layer?ambiance=<nom>&element=<type:id>[&state=<état>][&view=tv]` : un calque que la vue de
  l'écran contient, dans l'ambiance affichée ; sinon `404` (même réponse pour un élément inconnu ou caché).
- `POST /sessions/{id}/scene3d/props` : MJ courant ; `404` sur une carte 2D, `422` pour une porte, un élément du MJ, un
  élément ou un état inconnu.

Vérifications : `tests/test_scene3d.py` (rôles, REST, WebSocket, fichiers, historique), `tests/test_scene3d_browser.py`
(vrai navigateur, MJ et joueuse). Limites connues : l'état d'un élément mobile hors de vue n'est pas mémorisé côté joueur
(retour à l'état de départ) ; la prise d'effet d'une nouvelle version de la carte à la séance suivante est le lot 3.
