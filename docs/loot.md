# Écran du butin (CDC « Butin, inventaire de groupe et commerce », lot 1)

CDC v1.0 validé le 02/12/2026, exigences BU-4 à BU-7. Les objets, le sac commun, la caisse commune et le journal des
mouvements sont dans rpg-characters (lots 0 et 3, `rpg-characters/docs/party-inventory.md`). La table mène le
partage d'un butin trouvé sur les écrans de la partie ; elle écrit dans rpg-characters avec son jeton de service MJ
(`characters:state`), autorisé pour révéler, déplacer, partager et tenir la caisse (rpg-characters PR « la table
partage un butin au nom du MJ »).

## Parcours

1. Le MJ (humain, ou l'hôte d'une partie au MJ IA) ouvre un butin de la campagne (« Ouvrir un butin »). Un butin
   préparé devient trouvé à cet instant ; il s'affiche sur les écrans des joueurs présents (BU-4).
2. Chaque joueur touche « Je le veux » sur les objets qu'il veut pour son personnage, et peut changer d'avis tant que
   le partage est ouvert. L'argent va à la caisse commune ; le groupe peut choisir « Parts égales » (BU-5).
3. Le partage se fait quand le MJ touche « Partager maintenant », ou seul quand tous les joueurs connectés ont touché
   « J'ai fini » (partie au MJ IA comprise).
4. Un objet réclamé par plusieurs : le serveur tire un d20 pour chaque réclamant, le plus haut l'emporte ; les ex
   aequo en tête relancent entre eux (BU-6). Chaque dé est au journal de la partie (public), avec le nom des
   personnages.
5. Ce que personne n'a réclamé va au sac commun ; les pièces vont à la caisse. Parts égales : chaque personnage de la
   session reçoit la même part entière par monnaie, retirée de la caisse à son nom ; le reste indivisible y reste.
   rpg-characters n'a pas encore de bourse par personnage (lot 4) : la part est tracée au journal des mouvements.
6. Le MJ attribue un objet à un personnage ou le remet au sac commun à la main, pendant le partage ou après (BU-7).

## Secret et robustesse

- Un objet n'arrive sur un écran que par `item_id`, nom, description, quantité, poids et `identified`. Ni ses
  propriétés, ni son prix, ni sa référence du catalogue ne quittent le serveur, même pour le MJ (il les voit dans
  rpg-characters). Un butin préparé n'apparaît que dans la liste du MJ (`candidates`, 403 pour un joueur).
- Les réclamations sont sérialisées par salle et gardées en base : une coupure du joueur ne perd rien, l'écran relit
  `GET …/loot-shares` à la reconnexion.
- Le partage décide d'abord (dés tirés une fois et gardés), puis écrit dans rpg-characters. Chaque écriture a un
  identifiant d'opération dérivé du partage et de l'objet, et la version de l'objet lue à l'ouverture : un renvoi après
  une coupure (`loot.resolve`, ouvert aux joueurs pour un partage interrompu) rejoue sans rien dupliquer, et un objet
  déplacé entre-temps n'est jamais repris à son porteur (`skipped`). Une erreur durable sur un objet (409, fiche
  sortie de la campagne 422, objet disparu 404) le passe en `skipped` sans bloquer le reste ; un 404 alors que l'objet
  est toujours dans l'inventaire (table sans accès à la campagne), un 403 ou un 503 laissent le partage en
  `resolving` avec ce qui est déjà fait, et la connexion WebSocket reste ouverte. La partie continue (aucun blocage du
  tour).
- Les parts égales ne sont versées que si ce partage a mis les pièces dans la caisse : un butin déjà partagé
  autrement n'en verse aucune. Une part que la caisse ne peut plus payer (ou dont la fiche a quitté la campagne) est
  notée `missed` et l'argent reste dans la caisse. Un butin n'a qu'un partage ouvert dans toute la campagne.

## Contrat

États : `open` → `resolving` → `shared`. Vue (REST et `loot.updated`) : `share_id` (`loot-share/<uuid>`),
`loot_id`, `title`, `status`, `coins`, `coin_mode` (`purse` ou `split`), `items[]`, `claims` (`{item_id:
[character_ref]}`), `ready` (`[character_ref]`), `outcome` (`{item_id: {to, rounds, status, encumbrance?}}` ;
`rounds` = manches de dés `[{character_ref, total}]`), `split` (`{monnaie: {each, to, paid, missed?}}`), dates.

| WebSocket | REST | Qui |
|---|---|---|
| — | `GET /api/v1/sessions/{id}/loot-shares` (en cours et 5 derniers partagés) | tout participant |
| — | `GET …/loot-shares/candidates` (butins préparés et trouvés de la campagne) | MJ |
| `loot.open` `{operation_id, loot_id, lang}` | `POST …/loot-shares` | MJ |
| `loot.claim` `{share_id, item_id, claimed}` | `POST …/loot-shares/{share}/claims` | joueur avec un personnage |
| `loot.coins` `{share_id, mode}` | `POST …/loot-shares/{share}/coins` | tout participant |
| `loot.ready` `{share_id, ready}` | `POST …/loot-shares/{share}/ready` | joueur avec un personnage |
| `loot.resolve` `{share_id}` | `POST …/loot-shares/{share}/resolve` | MJ ; joueur pour reprendre un partage interrompu |
| `loot.assign` `{operation_id, item_id, to, share_id?}` | `POST …/loot-assignments` | MJ |

Codes d'erreur : `loot_already_open`, `loot_already_shared`, `loot_closed`, `loot_item_assigned`,
`loot_share_interrupted` (503). La TV n'envoie aucune commande du butin (403).

Pas encore d'outil MCP : le MJ IA ouvrira un butin par la REST ci-dessus quand le lot 2 (butin préparé et improvisé,
rpg-gm-agents) l'outillera.

## Tests

`tests/test_loot.py` (§13 : un dé par réclamant, un seul gagnant, rien de perdu ni de dupliqué avec réclamations
simultanées et coupure réseau ; propriétés et butin préparé jamais envoyés aux joueurs ; commandes WebSocket par le
vrai gestionnaire) et `tests/test_loot_browser.py` (téléphone 390 px et MJ).
