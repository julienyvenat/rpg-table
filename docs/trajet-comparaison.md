# Trajet : A* ou recast-navigation-js (MV-26b)

CDC Murs, portes, vision et éclairage v1.2, lot 6, MV-26b : A* simple et recast-navigation-js (MIT) sont comparés sur
trois cas, une grande carte (vitesse), une créature grande ou très grande qui ne passe pas partout et un déplacement
hors grille. A* reste le choix par défaut ; recast n'est retenu que s'il gagne nettement.

**Décision : A* reste.** recast ne gagne nettement sur aucun des trois cas, et son adoption coûterait un environnement
d'exécution Node/WASM à côté du service Python, un maillage par taille de créature et par joueur, reconstruit à chaque
porte ouverte ou case découverte. Rien ne change dans le service : `rpg_table/pathing.py` reste tel quel
([vision.md](vision.md), « Déplacements »).

## Banc

`scripts/bench-trajet/` : `bench.py` génère les cas et mesure l'A* du service (`Moves`, `route`), `bench.mjs` mesure
recast-navigation 0.44.0 (Node 24, WASM) sur les mêmes murs. recast n'est qu'une dépendance du banc, jamais du service.

```
cd scripts/bench-trajet && npm ci && cd ../.. && .venv/bin/python scripts/bench-trajet/bench.py
```

Côté recast : une maille de sol de la taille de la carte et, par mur, une boîte de 0,1 case d'épaisseur et de 2 de
haut ; voxels de 0,25 case ; la créature est un cylindre de rayon `taille / 2` moins un voxel (voir plus bas) ;
`maxPathPolys` porté à 4096 (à 256, la valeur par défaut, le trajet de la carte 200 × 200 est tronqué en chemin
partiel). Temps : le meilleur de 5 essais, NAS Intel i3-7100T, le 21/12/2026. Chargement du module WASM : 61 à 81 ms,
une fois par processus.

« Construction » : pour A*, la table des pas libres (`Moves`), gardée en cache par carte jusqu'au prochain changement
de murs ; pour recast, le maillage de navigation, à refaire à chaque changement de murs, pour chaque taille de créature.

## 1. Grande carte (vitesse)

Salles de 10 × 10 cases, une porte de 2 cases au hasard dans chaque mur intérieur, d'un coin à l'autre.

| carte | A* construction | A* trajet | recast construction | recast trajet |
|---|---|---|---|---|
| 60 × 60 | 0,9 ms | 5,5 ms | 24 ms | 0,36 ms |
| 120 × 120 | 3,3 ms | 26,5 ms | 104 ms | 0,44 ms |
| 200 × 200 | 7,9 ms | 43,5 ms | 280 ms | 0,74 ms |
| 200 × 200, arrivée enfermée | 8,0 ms | 44 ms, sans verdict (borne de 12 000 positions) ; 294 ms sans borne | 293 ms | 0,94 ms, bloqué |

Une requête recast est 15 à 60 fois plus rapide, mais une fois le maillage construit, et il se construit 25 à 37 fois
plus lentement que la table d'A*. A* reste sous 50 ms sur 200 × 200, hors de la boucle d'événements. Seul gain réel de recast : un verdict « bloqué » sur une très grande carte dont l'arrivée est
inaccessible, là où A* s'arrête à sa borne et laisse passer le déplacement. C'est un cas rare (une salle fermée sur une
carte de 200 × 200 cases), déjà assumé par le lot 6.

## 2. Créature grande ou très grande

Un mur en travers d'une carte de 40 × 20 cases, percé d'un passage de 1 à 4 cases ; tailles 1 (moyenne), 2 (grande),
3 (très grande), 4 (gigantesque).

| passage | taille 1 | taille 2 | taille 3 | taille 4 |
|---|---|---|---|---|
| 1 case | passe | bloquée | bloquée | bloquée |
| 2 cases | passe | passe | bloquée | bloquée |
| 3 cases | passe | passe | passe | bloquée |
| 4 cases | passe | passe | passe | passe |

A* et recast donnent les mêmes verdicts (une créature de taille n passe un passage de n cases, comme sur la grille du
SRD 5.2.1), mais recast n'y arrive qu'en réglant le rayon à `taille / 2` moins un voxel : avec le rayon exact, l'érosion
ferme le passage de la largeur exacte de la créature (taille 1 bloquée par un passage de 1 case, taille 2 par 2, etc.).
recast demande en outre un maillage par taille (4 à 5 ms ici, 280 ms sur 200 × 200) ; A* dérive l'emprise de chaque
taille de la même table, une fois par carte. Égalité sur le verdict, avantage A* sur la simplicité.

## 3. Déplacement hors grille

Salle ouverte de 60 × 60 cases, murs en biais et piliers, 10 trajets au hasard. Longueur à vol d'oiseau des centres.

| trajet | A* (cases) | A* (longueur) | recast (longueur) | ligne droite |
|---|---|---|---|---|
| 1 | 9 | 10,2 | 9,5 | 9,5 |
| 2 | 39 | 43,1 | 43,7 | 38,3 |
| 3 | 14 | 14,4 | 14,0 | 14,0 |
| 4 | 44 | 61,8 | 61,5 | 61,5 |
| 5 | 17 | 18,2 | 17,3 | 17,3 |
| 6 | 3 | 3,8 | 3,6 | 3,6 |
| 7 | 28 | 32,6 | 30,1 | 30,1 |
| 8 | 37 | 42,8 | 41,6 | 37,2 |
| 9 | 42 | 44,9 | 42,7 | 42,6 |
| 10 | 32 | 35,3 | 33,2 | 32,0 |

recast trace un trajet en ligne brisée, 0 à 8 % plus court à vol d'oiseau que l'escalier de cases d'A* (une fois plus
long : trajet 2, Detour ne garantissant pas le plus court chemin). Gain sans portée en jeu : les positions restent
aimantées aux cases, y compris sur une carte sans grille (`map.kind` `world`, [modes.md](modes.md)), et la distance se
compte en cases (une diagonale vaut une case, SRD 5.2.1), donnée par A*. Construction : 20 ms par maillage contre 0,5 ms.
Si un tracé plus lisse était un jour demandé à l'écran, un lissage du chemin d'A* par ligne de vue suffirait.

## Murs connus du joueur

Le calcul reste côté serveur, avec les seuls murs connus du joueur : A* le fait sans coût, en restreignant sa recherche
aux cases connues du joueur (un masque par requête, [vision.md](vision.md)). Avec recast, les cases connues ne suivent
pas les polygones du maillage : il faudrait un maillage par joueur, reconstruit à chaque case découverte, soit 280 ms à
chaque pas sur une carte de 200 × 200, pour chaque taille de créature.
