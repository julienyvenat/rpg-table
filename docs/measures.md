# Mesure des distances à la table — lot 1

Source : CDC « Mesure des distances » v1.0, validé le 07/12/2026 (MD-1, MD-2, MD-8, MD-9, MD-11). Le calcul est celui
de rpg-rules (`measure_path`, paquet 1.8.0, `docs/resolution-contract.md` dans rpg-rules). La table ne connaît ni la
méthode des diagonales ni le pas de la grille du système : tout vient du moteur, et d'une règle maison de l'univers.

## Parcours

1. **« 📏 Mesurer »** : sur « Voir la carte » (téléphone d'un joueur, 390 px) et sous la carte du MJ. L'outil marche
   aussi sur une carte en lecture seule : une mesure ne change rien à la partie.
2. **Règle à glisser** (MD-1) : le doigt part d'une case et glisse jusqu'à une autre ; la règle va de centre de case à
   centre de case et affiche sa longueur à plat (« 9 m (6 cases) ») sous le doigt, sans rien envoyer à la table
   (moins de 150 ms).
3. **Points de passage** (MD-2) : chaque nouvel appui ajoute un point ; glisser déplace ce dernier point. 50 points au
   plus. « Effacer » repart d'une règle vide.
4. **À l'arrêt du doigt** (doigt levé, ou immobile 350 ms) : un seul `POST /measures`, donc un seul appel à rpg-rules.
   La barre de l'outil affiche la distance du moteur, en mètres et en cases.
5. **Privée par défaut** (MD-8) : « Visible par vous seul ». Rien ne part vers les autres écrans.
6. **« Partager sur la télé »** (MD-9, MD-11) : la mesure s'affiche, en jaune, sur la télé et sur les cartes des
   joueurs et du MJ ; « Ne plus partager », « Effacer » ou « Fermer la règle » l'en retirent. Le MJ mesure et partage
   comme un joueur, et peut retirer de la télé une mesure partagée par un joueur.
7. **Moteur indisponible** : la table calcule la distance à plat (une case par pas, diagonales comprises, comme le
   SRD) et l'affiche « ≈ 9 m (6 cases) » avec « Distance approximative : le moteur de règles ne répond pas. » Jamais
   de blocage.

## Règle maison (diagonales)

La méthode des diagonales vient du paquet du système (`distances.diagonal_method`, `equal` pour D&D 5.2.1). Un univers
la change par une règle maison validée dans rpg-codex : cible `parameter/distances-diagonal-method`, mode `replace`,
recette `{"value": "alternate"}` (ou `euclidean`). La table relit les règles maison de l'univers (cache 30 s, partagé
avec les zones d'effet) et n'envoie à rpg-rules que celles qui règlent les distances. Codex injoignable : méthode du
système, note `house_rules_unavailable`.

## Ce qui ne révèle rien

- Le moteur ne reçoit que les points de la règle et la grille de la carte, **aucune créature** : un jeton caché ne
  pèse pas sur la réponse et n'y apparaît pas.
- Une mesure privée n'est diffusée à personne, pas même au MJ ; `GET /measures` ne la rend qu'à son auteur.
- Les mesures restent en mémoire de la table (5 par auteur au plus) : jamais dans le journal, jamais rejouées, perdues
  au redémarrage. La fin de la partie les efface toutes (`measure.cleared` pour les partagées) et une autre carte
  efface celles de l'ancienne : rien n'est conservé après la partie. On ne mesure que pendant la partie (409 en pause
  ou terminée).
- Limite du lot 1 : on peut poser la règle sur n'importe quelle case. « On ne mesure que ce qu'on voit » (MD-10) est le
  lot 3, avec la vision.

## API

| Route | Rôle |
|---|---|
| `POST /api/v1/sessions/{id}/measures` | `{measure_id, points: [{x, y}…], shared?, lang?}` (cases entières, 2 à 50 points, sur la carte, 2 000 cases au plus comme `max_path_cells` du moteur) → `{measure_id, actor_sub, points, shared, distance: {cells, feet, meters}, approximate, diagonal_method, notes}` |
| `GET /api/v1/sessions/{id}/measures?view=` | Les mesures partagées et les siennes ; `view=tv` (ou la télé) : les partagées seulement |
| `DELETE /api/v1/sessions/{id}/measures/{measure_id}` | L'auteur ; le MJ pour une mesure partagée (204) |

Une mesure appartient à son auteur : un autre ne la change pas (403 si elle est partagée, 404 si elle est privée). Les
mêmes points renvoyés avec `shared` changé ne rappellent pas le moteur. La télé ne mesure pas (403).

## WebSocket

Événements éphémères, sans `seq` ni rejeu, identiques pour tous les écrans : `measure.shared` (la mesure, telle que
`POST /measures` la renvoie) et `measure.cleared` (`{measure_id}`). Les écrans relisent `GET /measures` à chaque
(re)connexion.

## Vérification

- `tests/test_measures.py` : mètres et cases, segments, mesure privée vue de son seul auteur et partagée vue par la
  télé, les joueurs et le MJ (test par rôle), propriété, repli à plat, règle maison.
- `tests/test_measures_real.py` : vrai rpg-rules 1.8.0 et vrai rpg-codex, « 9 m (6 cases) » du jeton à la porte, règle
  maison `alternate`.
- `tests/test_measures_browser.py` : téléphone de 390 px (règle sous le doigt en moins de 150 ms, un appel à l'arrêt,
  point de passage, partage, distance approximative) et télé.
