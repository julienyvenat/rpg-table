# Zones d'effet à la table — lots 0 à 6

Source : CDC « Zones d'effet » v1.0, validé le 27/11/2026 (ZE-1 à ZE-18). Le calcul est celui de
rpg-rules (`area_of_effect`, RM-13, `docs/resolution-contract.md` dans rpg-rules). La table ne connaît aucune forme,
taille, portée ni seuil : tout vient du système de règles.

## Parcours

1. **« Voir la carte »** (ZE-1) : bouton de l'écran joueur (téléphone, tablette). Il ouvre la même vue publique que la
   télé (`view=tv`, lecture seule, brouillard et jetons cachés filtrés par le serveur), avec les gabarits en direct.
2. **Pavé tactile** (ZE-2, ZE-3) : « Placer une zone » ouvre une mini-carte. Le joueur choisit un de ses sorts
   (la forme, la taille et la portée sont lues dans la recette par rpg-rules), une forme libre, ou des flèches.
   Toucher pose le gabarit, glisser le déplace ou l'oriente (cône, ligne, cube). Un sort à portée « personnelle » part
   du bord du lanceur. Clavier : flèches pour viser, Entrée pour demander les règles.
3. **Pendant le glissement** (ZE-4, ZE-5b) : la table dessine le gabarit elle-même et en diffuse une image toutes les
   40 ms au plus (`zone.preview`, WebSocket). Rien n'est enregistré, rpg-rules n'est pas appelé. Le gabarit est
   aimanté à la grille (intersections) ; sur une carte sans quadrillage (`map.grid: false`), il se place librement.
4. **À l'arrêt du doigt** (doigt levé, ou immobile 350 ms) : un seul appel `POST /zones/check`, donc un seul appel à
   rpg-rules. Gabarit **vert** à portée, **rouge** hors de portée avec « Hors de portée » ; les créatures touchées
   passent en surbrillance chez le lanceur, sur la télé et sur chaque « Voir la carte » (ZE-8, ZE-9).
5. **Valider** n'est actif que si le gabarit est vert (ou non vérifié faute de règles). `POST /zones` refait le
   calcul côté serveur et refuse un gabarit hors de portée (422).
6. **Le MJ corrige** (ZE-10) : le panneau « Zones à confirmer » liste chaque gabarit validé, avec toutes les
   créatures de la carte ; il coche ou décoche, puis « Appliquer l'effet ». La table résout alors le sort par le
   moteur de règles avec **la liste confirmée** comme cibles (`cast_spell` + `targets`, ZE-11) : jets de la table,
   dégâts, états, ressources de la fiche, comme au lot 9. Une composante consommée est confirmée d'abord.
7. **Repli** : si rpg-rules ne répond pas, le gabarit est « non vérifié », reste validable, et le MJ choisit lui-même
   les créatures. Le catalogue propose alors des formes génériques (cercle, cône, ligne, carré) et le lanceur trace
   à la main la zone de son sort, sans vérification de portée. Une forme libre sans sort s'applique sans résolution
   (`outcome: manual`) : le MJ raconte l'effet. Une application interrompue (redémarrage) peut être relancée par le MJ
   après 120 s ; si le moteur de règles avait déjà résolu le sort, la table termine à partir de cette résolution
   enregistrée (mêmes cibles), sans la refaire : les dégâts ne sont jamais infligés deux fois.

## Seuil de couverture (ZE-7)

Le seuil vient du paquet du système (`zones.coverage_threshold`, 40 % pour D&D 5.2.1). Un univers le change par
une règle maison validée dans rpg-codex : cible `parameter/zones-coverage-threshold`, mode `replace`, recette
`{"value": 0.25}`. La table lit les règles maison de l'univers (`GET /universes/{slug}/house-rules/context`, cache
30 s) et n'envoie à rpg-rules que celles qui règlent les zones. Codex injoignable : seuil du système, note
`house_rules_unavailable`.

## API

| Route | Rôle |
|---|---|
| `GET /api/v1/sessions/{id}/zones/catalog` | Formes du système (géométrie, libellé), seuil, paramètres réglables, grille de la carte |
| `POST /api/v1/sessions/{id}/zones/template` | `{user, spell, slot_level?}` → forme, taille et portée du sort (aperçu `cast_spell` de rpg-rules) |
| `POST /api/v1/sessions/{id}/zones/check` | `{placement_id, user?, spell?, template, range_feet?}` → `in_range`, `touched`, `cells`, seuil |
| `POST /api/v1/sessions/{id}/zones` | Même corps + `operation_id` → gabarit `pending` (idempotent) |
| `GET /api/v1/sessions/{id}/zones?status=` | Tous pour le MJ, les siens pour un joueur |
| `POST /api/v1/sessions/{id}/zones/{zone}/apply` | MJ : `{operation_id, expected_version, targets, confirm_consumption?}` |
| `POST /api/v1/sessions/{id}/zones/{zone}/cancel` | Auteur ou MJ : `{operation_id}` |
| `POST /api/v1/sessions/{id}/zones/{zone}/move` | Lanceur (zone que les règles laissent déplacer) ou MJ : `{operation_id, template}` |
| `POST /api/v1/sessions/{id}/zones/{zone}/end` | Lanceur ou MJ : `{operation_id}` |
| `POST /api/v1/sessions/{id}/zones/{zone}/reveal` | MJ : `{operation_id, reason: revealed\|discovered}` |

`GET /zones?status=active` rend à tous les zones durables visibles (joueurs et télé compris) ; `ended` les zones
terminées. Les autres statuts restent : tous pour le MJ, les siens pour un joueur.

Un joueur ne vise qu'avec son propre personnage ; il ne fixe ni la taille ni la portée d'un sort (celles de la
recette s'imposent) ni la portée d'une forme libre. Le calcul envoie à rpg-rules toutes les créatures, cachées
comprises (ZE-6) : le MJ voit dans sa liste un dragon caché pris dans la boule de feu d'un joueur. Le joueur et la
télé ne reçoivent que les créatures qu'ils voient. Chaque créature en l'air y part avec son altitude (`altitude_m`,
CDC Hauteur et altitude, HA-9) : une sphère touche une créature en l'air dans son rayon, pas au-delà, et un cône
soufflé au sol ne touche pas une créature à 15 m. L'origine d'un gabarit reste au sol.

## WebSocket

`zone.preview` (commande) : `{placement_id, state: drag|idle|clear, template?, arrows?, user?, label?}`. Pas d'ack,
pas de `seq`, jamais rejoué. Seau de débit dédié (40 images, 30/s) ; dans la file d'envoi, seule la dernière image
de chaque gabarit attend (les plus anciennes sont remplacées). L'appartenance est revérifiée au plus toutes les 2 s
pour ces images, à chaque message pour le reste. Risque accepté : pendant ces 2 s, un membre retiré ou un MJ
rétrogradé garde son rôle en cache et peut recevoir encore quelques images (la fin du jeton, elle, est toujours
vérifiée). Les images d'un joueur ne vérifient pas que `user` est son personnage : c'est purement visuel, la
vérification se fait au calcul (`/zones/check`). Un gabarit appartient à l'auteur de sa première image : un autre
joueur ne peut ni le déplacer, ni le vérifier, ni l'effacer (403) ; le MJ le peut.

Un gabarit lancé depuis un jeton caché du MJ (souffle d'un dragon caché) reste sur les écrans du MJ : ni ses images,
ni son résultat ne vont aux joueurs et à la télé, et une fois appliqué, ils n'en reçoivent ni l'origine, ni les cases,
ni le jeton. Les zones cachées à proprement parler sont le lot 5.

Événements : `zone.preview` (images relayées avec `actor_sub` ; état `checked`/`submitted` avec `in_range`,
`touched`, `cells`), `zone.pending` (MJ seulement : gabarit validé, corrigé, appliqué ou annulé) et `zone.applied`
(liste appliquée). Les joueurs et la télé ne reçoivent dans `touched` et `targets` que les jetons qu'ils voient.
À l'application, `rules.resolved` et le `change` de `state.updated` ne nomment pas non plus, pour eux, les jetons
cachés touchés (dégâts, états) ; le MJ reçoit la liste complète.

## Zones durables (lot 4, ZE-12 à ZE-15)

Le paquet 1.4.0 de rpg-rules marque les sorts dont la zone reste (Nuage puant, Brume mortelle, Nuage incendiaire,
Fléau d'insectes…) : `spell.cast` porte `lingering` (déclencheurs, « une fois par tour », déplacement). À
l'application, le gabarit devient **actif** au lieu d'« appliqué » ; la table garde dans `durable` :

| Champ | Rôle |
|---|---|
| `triggers` | `enter`, `turn_start`, `turn_end`, `moved_into`, tels que la recette les donne |
| `once_per_turn`, `hits` | Une créature n'est frappée qu'une fois par tour (round et créature active) ; les cibles du lancement comptent |
| `concentration`, `expires_at` | Fin : concentration du lanceur rompue (ou portée sur un autre sort), ou horloge de jeu ≥ `expires_at` |
| `moves` | Déplaçable par son lanceur (ZE-15) ; le MJ peut déplacer toute zone |
| `visibility`, `armed`, `effect` | Zone cachée et effet d'une zone du MJ (lot 5) |

- **Affichage** (ZE-12) : chaque écran (télé, « Voir la carte », pavé, MJ) relit `GET /zones?status=active` et les
  dessine en violet, avec leurs cases. Les événements `zone.active`, `zone.moved`, `zone.revealed`, `zone.ended`
  mettent à jour les cartes. Panneau « Zones sur la carte » : déclencheurs, fin, et pour le lanceur ou le MJ
  Déplacer / Mettre fin (et Révéler / Découverte pour une zone cachée).
- **Déclencheurs** (ZE-13) : la table compare les cases occupées par le jeton aux cases de la zone (calculées par
  rpg-rules au placement). Un jeton qui **entre** (déplacement), la créature dont le **tour finit** puis celle dont le
  **tour commence** (tour suivant), une créature sur laquelle la zone **se déplace** : la table envoie
  `zone_trigger` à rpg-rules avec le contexte complet. Limite : un déplacement est comparé de sa case de départ à sa
  case d'arrivée ; un jeton qui **traverse** une zone sans s'y arrêter ne la déclenche pas (la table ne connaît pas le
  chemin suivi) : le MJ applique l'effet à la main. Une fin de tour compte dans le tour qui finit. rpg-rules dit si la zone agit (`triggered`) et demande les
  jets ; la table lance ses dés, applique dégâts (fiches comprises) et états, et diffuse `zone.triggered`
  (`zone`, `creature`, `trigger`, `outcome`, `resolution_id`). Un renvoi au MJ entre dans sa file. Jamais bloquant :
  une erreur laisse le déplacement et le tour se faire. Le changement d'état s'appelle `zones.triggered` ; il ne
  s'annule pas depuis la console (les fiches ont pu changer).
- **Fin** (ZE-14) : vérifiée après chaque résolution de règles, avance de l'horloge et changement de tour ; la zone
  passe à `ended` (`end_reason` : `concentration`, `duration`, `manual`) et disparaît de toutes les cartes. Les états
  qu'elle a posés finissent avec la concentration par rpg-rules (`end.concentration`). Relancer un sort à
  concentration met fin à la zone du lancement précédent. Une zone lancée depuis un jeton du seul MJ est dessinée
  pour tous (ses cases), sans nommer ce jeton.
- **Déplacement** (ZE-15) : même pavé, même aperçu en direct, même vérification de portée par rpg-rules (portée
  enregistrée au lancement : le sort n'est pas relancé, il peut ne plus rester d'emplacement) ; la forme et la taille
  restent celles du sort. Le pavé reprend l'identifiant de placement de la zone : une zone cachée déplacée reste sur
  les écrans du MJ. La distance permise par le sort (`moves.feet`) est affichée, pas imposée : le MJ
  corrige.
- **SRD 5.2.1** : le Nuage puant n'agit qu'au **début du tour** d'une créature dans la sphère ; l'entrée est signalée
  à rpg-rules, qui répond `triggered: false`. La Brume mortelle agit à l'entrée, en fin de tour et quand elle se
  déplace sur une créature, une fois par tour.

## Zones cachées (lot 5, ZE-16, ZE-17)

- Le MJ coche « Zone cachée » sur le pavé (ou `hidden: true`) : images en direct, vérification, validation,
  application et effacement n'arrivent qu'aux écrans du MJ et de la console de l'hôte. Aucune route ni aucun outil
  ne la rend à un joueur ou à la télé (liste vide, 404 sur ses actions, événements `visibility: gm` ; la télé demande
  `view=tv`, même ouverte avec le compte du MJ), et l'item
  correspondant de `zones.triggered` est retiré de leur journal.
- **Zone du MJ sans sort** (piège, zone durable libre) : « Zone qui reste sur la carte » et son effet
  (`effect` : `triggers`, `save {ability, dc, on_success}`, `damage [{dice, damage_type}]` **ou** `condition`,
  `single_use`). Elle est active dès sa pose. À chaque déclenchement, la table demande à rpg-rules `damage` ou
  `apply_condition` sur la créature ; sans dégâts ni état, le MJ est seulement prévenu (`outcome: manual`). Un piège
  à usage unique reste sur la carte, désarmé.
- **Découverte** : un piège déclenché par une créature visible est découvert d'office (`revealed.reason:
  triggered`) ; le MJ déclare une zone découverte après un jet de Perception réussi (bouton « Découverte »,
  `reason: discovered`) ou la révèle (`revealed`). Les joueurs voient alors sa forme, pas son effet (DD, dégâts).

## Outils du MJ IA (lot 6, ZE-18)

`zone_catalog`, `check_zone`, `place_zone`, `list_zones`, `apply_zone`, `cancel_zone`, `move_zone`, `end_zone`,
`reveal_zone` (voir [api-mcp.md](api-mcp.md)) : mêmes routes, mêmes droits et même filtrage que le MJ humain.

## Vérification

- `tests/test_zones_durable.py` : double de rpg-rules ; entrée, début de tour, une fois par tour, fin par
  concentration et par durée, déplacement, piège caché filtré (REST, WebSocket) puis découvert, révélation, outils MCP.
- `tests/test_zones_durable_real.py` : vrais services ; Nuage puant du paquet 1.4.0 (entrée sans effet, sauvegarde au
  début du tour, disparition à la rupture de concentration) et piège à gaz caché déclenché.
- `tests/test_zones_browser.py` : zone durable sur la télé et « Voir la carte » à 390 px, fin, panneau du joueur ;
  piège caché vu du MJ seul, « Découverte », pavé du MJ. Captures : `docs/proofs/zones/`.

## Hors v1

Murs, lignes de vue et zones en 3D : le MJ corrige la liste. Animations des effets.
