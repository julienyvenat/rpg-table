# Jets cachés (lots 1 à 3)

CDC « Jets cachés » v1.0 (validé le 27/11/2026) : jet secret du MJ, jet de joueur à difficulté cachée, révélation,
annulation avec jet à refaire. Le jet de groupe (lot 4) et les outils du MJ IA (lot 5) viendront ensuite.

## Règles de visibilité

- Le serveur de table est seul à connaître le résultat d'un jet secret et la difficulté (SEC-1). Il tire tous les
  dés (SEC-3). Chaque réponse REST, chaque résultat MCP et chaque événement WebSocket passe par
  `project_hidden_roll` (`rpg_table/hidden_rolls.py`).
- **Jet secret** (`kind: secret`) : les joueurs et la TV ne reçoivent que `gm.rolling` et un `hidden_roll.updated`
  réduit à l'identifiant, au type, au statut, à l'auteur et aux horodatages. Rien d'autre, même masqué.
- **Jet demandé** (`kind: requested`) : toute la table voit la demande (type de jet, expression, joueur), puis le dé
  et le total. La difficulté, l'issue et la raison restent au MJ.
- **Révélation** : résultat, difficulté et issue passent à toute la table. La raison et la règle citée restent au MJ.
- **Annulation** : le jet annulé reste dans le journal MJ, marqué « annulé », et un nouveau jet le remplace
  (`replaces` / `replaced_by`). Un jet secret est retiré aussitôt. Un jet demandé redevient une demande au joueur.
  Un jet secret annulé disparaît pour les joueurs.
- La TV est un public de joueurs, même ouverte avec le compte du MJ : `GET /hidden-rolls?view=tv` et le WebSocket
  `view: tv` envoient la projection publique. Un WebSocket `view: tv` ne peut envoyer aucune commande `hidden_roll.*` (403).
- Avec un MJ IA, l'hôte (compte humain qui a le rôle MJ) peut seulement révéler. Le serveur lui refuse la création,
  l'issue narrée et l'annulation (`409 human_gm_required`), sur REST, MCP et WebSocket (IA-5).

## Statuts

`requested` (attend le dé du joueur) → `rolled` (dé tiré, issue connue du MJ) → `resolved` (le MJ a narré l'issue :
le rappel du joueur disparaît) → `revealed`. `cancelled` depuis `requested`, `rolled` ou `resolved`. Un jet secret
naît `rolled`.

## Contrats

| REST | WebSocket | MCP | Qui |
|---|---|---|---|
| `POST /hidden-rolls` | `hidden_roll.create` | `hidden_roll` | MJ courant |
| `POST /hidden-rolls/{id}/roll` | `hidden_roll.roll` | `roll_hidden_request` | Joueur visé seulement |
| `POST /hidden-rolls/{id}/resolve` | `hidden_roll.resolve` | `manage_hidden_roll` (`action=resolve`) | MJ |
| `POST /hidden-rolls/{id}/reveal` | `hidden_roll.reveal` | `manage_hidden_roll` (`action=reveal`) | MJ, hôte d'un MJ IA |
| `POST /hidden-rolls/{id}/cancel` | `hidden_roll.cancel` | `manage_hidden_roll` (`action=cancel`) | MJ |
| `GET /hidden-rolls[?status=&view=tv&recent=true]` | `hidden_rolls.snapshot` à la reprise | `list_hidden_rolls` | Tous, projeté |

`recent=true` (sans `status` ni `offset`) et `hidden_rolls.snapshot` renvoient tous les jets ouverts (`requested`,
`rolled`, `resolved`) puis les `limit` jets clos les plus récents : une demande en attente n'est jamais coupée par la
pagination.

Chaque commande porte un `operation_id` stable : une relance renvoie le même reçu, jamais un nouveau dé.
Événements : `hidden_roll.updated` (vue projetée), `roll.result` (dé public d'un jet demandé), `gm.rolling`
(indicateur, pour les joueurs et la TV). Journal de session : entrées `visibility: gm` pour la création, le dé et
l'annulation, `visibility: public` pour la révélation.

## Écrans

- **Vue MJ** (les trois modes) : panneau « Jets cachés ». Il propose « Jet secret du MJ » ou « Jet demandé à un
  joueur », avec le type de jet, l'expression, la difficulté cachée (obligatoire pour un jet demandé), le joueur et la
  raison. Chaque jet affiche dé, bonus, total, difficulté, issue, heure, raison et règle (JC-4), avec les boutons
  « Issue narrée », « Révéler à la table » et « Annuler et refaire » (motif demandé). Le « jet caché » des actions
  rapides et l'option « Jet secret » du panneau Dés passent par ce flux. Le jet public reste disponible (JC-7).
- **Console de l'hôte** (MJ IA) : même liste, en lecture, avec « MJ IA » et la règle citée. L'hôte peut seulement
  révéler (IA-5).
- **Téléphone du joueur** : « Le MJ lance les dés… », sa demande de jet avec « Lancer les dés », puis
  « Ton jet : 17 · En attente de la décision du MJ » jusqu'à l'issue narrée (JC-9). Il voit aussi qui est attendu
  et les jets révélés. La liste est relue à chaque connexion : une demande survit à une reconnexion.
- **TV** : l'indicateur, les joueurs attendus et les jets révélés, sans bouton.

Textes de l'indicateur et du rappel en français et en anglais (`lang` de la table).

## Tests

- `tests/test_hidden_rolls.py` : tirage et issue, projection, aucune fuite par rôle sur REST, MCP et WebSocket,
  reprise, révélation, annulation, liste TV.
- `tests/test_hidden_rolls_browser.py` : parcours navigateur du MJ (jet secret, jet demandé, issue narrée,
  révélation, annulation), de l'hôte, du joueur à 390 px (indicateur, jet, rappel, reconnexion, révélation) et de
  la TV.
