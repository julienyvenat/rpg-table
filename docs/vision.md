# Murs, portes et vision par personnage (lot 3)

CDC « Murs, portes, vision et éclairage » (v1.0), lot 3 : MV-5 à MV-13, MV-27, MV-28. Chaque joueur ne reçoit que ce
que voit son personnage, calculé par la table ; la télé reçoit la vision du groupe ; le MJ voit tout. Code :
`rpg_table/vision.py` (lignes de vue), `rpg_table/vision_store.py` (murs, mémoire, audiences), `state.project_state`.
Tests : `tests/test_vision.py`, `tests/test_vision_roles.py`, `tests/test_vision_browser.py`.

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
- **Lot 4** (lumière, vision dans le noir) restreindra cette ligne de vue : point d'extension `vision.sight`.

## Audiences

| Audience | Vision |
|---|---|
| Joueur | Union des jetons de PJ publics qu'il contrôle (`owner_sub`, MV-5, MV-6) |
| Télé appairée (jeton TV) | Union de tous les PJ publics de la carte (MV-8) ; un MJ en vue télé la reçoit aussi |
| MJ, MJ IA | Tout (MV-9) ; `vision: {walls, status}` dans son état |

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

`tests/test_vision.py` mesure, sur la carte de référence (60 × 60 cases, 500 murs, 20 jetons ; les 30 lumières
viennent avec le lot 4), le coût de la vision après un déplacement : vue du jeton déplacé, mémoire, vues de quatre
joueurs et de la télé, comparé au même déplacement sans murs : quelques dizaines de millisecondes, sous les 100 ms du
CDC.

## Migration

Tables additives `mapwalls` et `exploration`, créées si absentes au démarrage (même règle que les zones) ; aucune donnée
existante n'est modifiée. Dépendance `numpy`.
