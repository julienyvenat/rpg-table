# Zones d'effet à la table — lots 0 à 3

Source : CDC « Zones d'effet » v1.0, validé le 27/11/2026 (ZE-1 à ZE-11 pour ces lots). Le calcul est celui de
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

Un joueur ne vise qu'avec son propre personnage ; il ne fixe ni la taille ni la portée d'un sort (celles de la
recette s'imposent) ni la portée d'une forme libre. Le calcul envoie à rpg-rules toutes les créatures, cachées
comprises (ZE-6) : le MJ voit dans sa liste un dragon caché pris dans la boule de feu d'un joueur. Le joueur et la
télé ne reçoivent que les créatures qu'ils voient.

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

## Hors de ces lots

Zones durables, déclencheurs à l'entrée et au début du tour, zones cachées (lots 4 et 5) ; outils du MJ IA (lot 6).
Murs, lignes de vue et zones en 3D sont hors v1 : le MJ corrige la liste.
