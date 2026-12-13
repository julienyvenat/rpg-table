# Étal du marchand (CDC « Butin, inventaire de groupe et commerce », lot 4)

CDC v1.0 validé le 02/12/2026, exigences BU-15 à BU-19. Le commerce se joue en **mode narration** : pas de mode
« commerce », l'étal est un panneau de l'écran de jeu, comme le butin (lot 1, [loot.md](loot.md)).

Qui tient quoi :
- **rpg-codex** : le marchand préparé (élément `merchant` d'une scène : lieu, stock, prix, stock caché, difficulté de
  marchandage, rachète ou non ; `rpg-codex/docs/preparation.md`).
- **rpg-rules** (paquet 1.7.0) : prix d'achat (`trade_offer`), prix de rachat à moitié (BU-18), stock généré
  (`merchant_stock`, graine), marchandage (`haggle`), pièces données et rendues (`trade_payment`). Aucun prix ni barème
  n'est écrit dans la table.
- **rpg-characters** : bourses des personnages, caisse commune, objets et journal ; `POST …/inventory/trades` change
  bourse, objet et journal ensemble, idempotent par `operation_id` (`rpg-characters/docs/party-inventory.md`). La table
  y passe la langue de l'étal (`?lang=`) : un objet du SRD acheté est nommé dans la langue de la partie.

## Parcours

1. Le MJ (ou le MJ IA, outil `open_market_stall`) ouvre l'étal d'un marchand préparé (liste `candidates`) ou improvisé.
   Sans stock préparé, le moteur de règles le génère à partir du type de marchand, du lieu et d'une graine (BU-15).
2. L'étal s'affiche sur les écrans des joueurs : marchandises, prix, et ce que le groupe peut vendre (objets du sac
   commun et des personnages) avec l'offre de rachat du marchand.
3. « Acheter » en un clic, payé depuis la bourse du personnage, ou « avec la caisse » (BU-16). « Vendre » en un clic
   crédite la bourse du personnage, ou la caisse pour un objet du sac commun.
4. « Marchander » : Persuasion, Tromperie ou Intimidation, une seule tentative par personnage et par objet. La table
   tire le d20, rpg-rules conclut contre la difficulté du marchand (ou, à défaut, celle qu'il propose) : -10 % à
   l'achat, +10 % à la vente, pour ce personnage seulement (BU-17).
5. Le MJ joue le marchand (BU-19) : autre prix d'une marchandise ou d'un rachat, refus, stock caché montré ou repris
   (outil `answer_market` pour le MJ IA), puis il ferme l'étal.

## Secret et robustesse

- Un joueur (et la télé) ne reçoit jamais : le stock caché, la difficulté du marchandage (`haggle_dc`, ni dans la vue,
  ni dans la réponse au marchandage), la référence du catalogue d'une marchandise, les réponses du marchand en attente.
  Le MJ reçoit la vue complète ; `market.updated` est envoyé à chacun dans sa vue.
- Un objet inconnu du groupe n'a pas de prix de rachat tant que le MJ n'en donne pas : sa valeur dirait ce qu'il est.
- Rachat : moitié du prix (BU-18) ; une gemme ou un objet d'art (prix entier dans le SRD) se règle par la réponse du
  marchand (`market.set` avec `item_id` et `price_cp`).
- Un achat ou une vente porte un identifiant d'opération dérivé de l'étal, du compte et de l'opération de l'écran. Il
  est d'abord réservé dans l'étal (stock décompté, échange `pending` avec la requête exacte), puis écrit dans
  rpg-characters, puis marqué `done`. Coupure (5xx) : la réservation reste et un renvoi rejoue la même requête, même
  si le prix a changé entre-temps ; rien n'est payé, créé, retiré ni décompté deux fois. Refus (bourse insuffisante,
  objet qui a changé de mains : la vente porte `from_holder`) : la réservation est rendue. Les commandes sont
  sérialisées par salle ; l'écran bloque le bouton d'un échange envoyé jusqu'à la mise à jour suivante.
- Un objet du sac commun vendu par un joueur l'est toujours au profit de la caisse. Un marchandage réussi garde son
  écart si le MJ change ensuite le prix. Les marchandises ont des identifiants opaques (`line-<8 hex>`) : un trou de
  numérotation ne trahit pas un stock caché, et un échange sur une marchandise cachée n'apparaît pas aux joueurs.
- Une marchandise inconnue du codex (`identified: false`, `properties`) arrive inconnue dans l'inventaire du groupe ;
  ses propriétés ne quittent jamais le serveur vers un joueur.
- Moteur de règles injoignable : pas de prix inventé (marchandise « prix à demander », que le MJ fixe) ; le
  marchandage répond `market_rules_unavailable` (503). La partie continue.

## Contrat

Vue : `stall_id` (`market-stall/<uuid>`), `merchant`, `status` (`open`, `closed`), `buys`, `stock[]` (`line_id`,
`name`, `description`, `quantity`, `weight_lb`, `price_cp`, `refused` ; MJ : `ref`, `hidden`), `quotes`
(`{item_id: {name, holder, quantity, price_cp, refused}}`), `haggles[]` (`character_ref`, `side`, `target`, `skill`,
`total`, `success`, `price_cp`, `new_price_cp`), `trades[]` (20 derniers), dates ; MJ : `haggle_dc`, `merchant_ref`,
`deals`. Prix en pièces de cuivre (pc).

| WebSocket | REST | Qui |
|---|---|---|
| — | `GET /api/v1/sessions/{id}/market-stalls` (ouverts et 3 derniers fermés) | tout participant (vue selon le rôle) |
| — | `GET …/market-stalls/candidates` (marchands préparés du codex) | MJ |
| `market.open` `{operation_id, element_id \| merchant, seed?, lang}` | `POST …/market-stalls` | MJ |
| `market.set` `{stall_id, line_id \| item_id, price_cp?, refused?, hidden?}` | `POST …/market-stalls/{stall}/answers` | MJ |
| `market.close` `{stall_id}` | `POST …/market-stalls/{stall}/close` | MJ |
| `market.haggle` `{stall_id, side, line_id \| item_id, skill, character_ref?}` | `POST …/market-stalls/{stall}/haggles` | joueur (son personnage) ; MJ pour un personnage |
| `market.trade` `{operation_id, stall_id, side, line_id \| item_id, quantity, payer, character_ref?}` | `POST …/market-stalls/{stall}/trades` | joueur (son personnage) ; MJ |

Codes d'erreur : `market_closed`, `market_refused` (refusé, sans prix, ou marchand qui ne rachète pas),
`market_sold_out`, `market_already_haggled`, `market_rules_unavailable` (503). La TV n'envoie aucune commande (403).

MCP (MJ IA) : `list_market_stalls`, `open_market_stall`, `answer_market`, `close_market_stall`.

## Tests

`tests/test_market.py` (§13 : un marchandage réussi baisse le prix et la difficulté reste cachée, par rôle ; stock
caché jamais envoyé aux joueurs ; achat et vente sans perte ni doublon après une coupure ; rachat à moitié, refus et
contre-offre du marchand ; commandes WebSocket par le vrai gestionnaire, la TV ne fait que regarder).
