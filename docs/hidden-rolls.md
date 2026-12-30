# Jets cachés (lots 1 à 4)

CDC « Jets cachés » v1.0 (validé le 27/11/2026) : jet secret du MJ, jet de joueur à difficulté cachée, jet de groupe,
révélation, annulation avec jet à refaire. Les outils du MJ IA (lot 5) sont dans rpg-gm-agents
(`docs/hidden-rolls.md` de ce dépôt).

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
- **Jet de groupe** (`kind: group`, JC-10) : une ligne `group` porte la difficulté et l'issue de groupe ; chaque joueur
  concerné reçoit un jet demandé ordinaire qui pointe vers elle (`group_id`), avec sa propre expression (bonus de sa
  fiche) ou celle du groupe. La table voit chaque demande, chaque dé et chaque total, et l'état du groupe ; jamais la
  difficulté, ni les issues, ni le nombre de réussites avant la révélation.
- La TV est un public de joueurs, même ouverte avec le compte du MJ : `GET /hidden-rolls?view=tv` et le WebSocket
  `view: tv` envoient la projection publique. Un WebSocket `view: tv` ne peut envoyer aucune commande `hidden_roll.*` (403).
- Avec un MJ IA, l'hôte (compte humain qui a le rôle MJ) peut seulement révéler. Le serveur lui refuse la création,
  l'issue narrée et l'annulation (`409 human_gm_required`), sur REST, MCP et WebSocket (IA-5).

- **Jets en un clic, lot 3** : une demande peut viser le jet de la fiche (`check`), se passer de difficulté (le MJ
  tranche avec le total), recevoir un vrai dé (`entered`, `mode`) ou être secrète (`secret` : le joueur touche, seul le
  MJ voit le dé et le total ; au vrai dé, le MJ tape le sien). Détail : `docs/one-click-rolls.md`.

## Règle de groupe (lot 4)

La table ne code aucune règle : à la création du groupe, elle lit `group_check` dans le catalogue de résolution de
l'édition (`GET /api/v1/editions/{edition}/resolution` de rpg-rules) et garde la règle avec sa citation dans
`result.rule` (MJ seul). Règle connue : `at_least_fraction` (le groupe réussit si au moins `numerator/denominator`
des membres réussissent ; SRD : la moitié). Quand le dernier membre actif a lancé, la table calcule l'issue de chaque
membre (total ≥ difficulté) puis celle du groupe (`result.summary` : membres comptés, réussites, requis). Si rpg-rules
ne répond pas ou publie une règle inconnue, `result.rule` est vide, l'issue de groupe reste vide et le MJ tranche ;
le journal MJ le dit (« règle de groupe indisponible, le MJ tranche »).

Un joueur absent ne bloque jamais le groupe (CDC §11) : sa demande survit à la reconnexion, et le MJ peut « avancer
sans les absents » (`resolve` sur le groupe) : l'issue est calculée sur ceux qui ont lancé et les demandes restantes
sont closes.

## MJ IA (lot 5)

Les outils du MJ IA sont dans rpg-gm-agents. Côté table : quand un joueur lance un jet demandé par le MJ IA (pour un groupe,
quand le dernier membre a lancé), la table met en file un tour du MJ IA au nom de ce joueur (`HiddenRollTurn`, texte
« Jet lancé · Perception : 17 »), envoyé à gm-agents avec `trigger: "hidden_roll"` : le MJ IA narre l'issue, sans la
difficulté, puis clôt le jet (`resolve`), et le rappel du joueur disparaît. Si le tour ne peut pas être mis en file (MJ IA non
relié, file pleine), le jet reste acquis et l'issue est narrée au tour suivant du MJ IA.

## Statuts

`requested` (attend le dé du joueur) → `rolled` (dé tiré, issue connue du MJ) → `resolved` (le MJ a narré l'issue :
le rappel du joueur disparaît) → `revealed`. `cancelled` depuis `requested`, `rolled` ou `resolved`. Un jet secret
naît `rolled`. Un groupe passe à `rolled` quand tous ses membres actifs ont lancé ; `resolve` sur un groupe clôt aussi
les demandes de ses membres, `reveal` révèle le groupe et les jets de ses membres, `cancel` annule le groupe et ses
membres et refait tout le groupe (corrections appliquées à tous). Annuler un seul membre lui envoie une nouvelle
demande et rouvre le groupe (`requested`), dont l'issue est recalculée après son nouveau jet.

## Contrats

| REST | WebSocket | MCP | Qui |
|---|---|---|---|
| `POST /hidden-rolls` (`kind: secret | requested | group`, `members` pour un groupe) | `hidden_roll.create` | `hidden_roll` | MJ courant |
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
- **Jet de groupe** (vue MJ) : « Jet de groupe », les joueurs concernés (au moins deux), chacun avec une expression
  propre facultative. Les membres s'affichent sous leur groupe : dé, bonus, total, issue et statut par joueur, puis
  « 2/3 réussites (requis 2) », l'issue du groupe et la règle citée. Boutons : « Avancer sans les absents » (tant qu'un
  membre n'a pas lancé), « Issue narrée », « Révéler à la table », « Annuler et refaire » ; « Refaire ce jet » pour un
  seul membre.
- **Console de l'hôte** (MJ IA) : même liste, en lecture, avec « MJ IA » et la règle citée. L'hôte peut seulement
  révéler (IA-5).
- **Téléphone du joueur** : « Le MJ lance les dés… », sa demande de jet avec « Lancer les dés », puis
  « Ton jet : 17 · En attente de la décision du MJ » jusqu'à l'issue narrée (JC-9). Il voit aussi qui est attendu
  et les jets révélés. La liste est relue à chaque connexion : une demande survit à une reconnexion.
- **TV** : l'indicateur, les joueurs attendus et les jets révélés, sans bouton.

Textes de l'indicateur et du rappel en français et en anglais (`lang` de la table).

## Issue d'un jet à difficulté selon le module de la campagne (CDC Systèmes de règles multiples, SR-1)

L'issue d'un jet caché qui a une difficulté et un seul d20 (`1d20+bonus`) vient du moteur de règles de la campagne, pas de
la table. Avant le tirage, la table envoie à rpg-rules (`POST /api/v1/editions/{édition}/resolve`) un `ability_check` au
DD du jet, avec un `rollers` au modificateur du jet et les vingt faces du dé déjà posées ; la réponse donne l'issue de
chaque face, et le tirage retient celle du dé tiré (aucun dé n'est tiré par le moteur, RM-3).

- `outcome` garde le nom du moteur : `critical_success`, `success`, `failure`, `critical_failure` (Starfinder 2e),
  `success` ou `failure` (5e : `degree` absent, `success` booléen). Le groupe compte `success` et `critical_success`.
- `result.outcome_label` : le libellé du degré, pris dans `degrees` de la vue du module, dans la langue du jet ; il
  sert au journal du MJ. Les joueurs ne le reçoivent qu'avec la révélation.
- Un degré que le module ne nomme pas (absent de `degrees`) n'a pas de `outcome_label` : le journal et l'écran disent
  « réussite » s'il compte comme un succès (`success`, `critical_success`), sinon « échec ».
- `result.outcome_source` (MJ seul) : `rules` (le moteur a jugé le dé), `fallback` (le moteur a été interrogé et n'a pas
  répondu : l'issue est « réussite si total ≥ DD, sinon échec », sans degré, et l'interface du MJ écrit « (repli) ») ou
  `not_judged` (le jet n'est pas un seul d20, la campagne est en texte seul ou son module n'a pas de d20 : le moteur n'est
  pas interrogé, même issue, rien n'est signalé).
- Le MJ IA ne reçoit plus `crit` pour un jet, **en 5e comme en Starfinder 2e** : un 20 ou un 1 naturel n'a pas le même
  effet selon le module (en Starfinder 2e il déplace d'un degré, ce n'est pas un critique) ; il lit `natural` et l'`outcome`
  du moteur. Le résultat stocké d'un jet caché ne porte plus `crit` (ni la vue MJ REST, ni `list_hidden_rolls`, ni l'outil
  `hidden_roll`) ; seul le plateau de dés (`evaluate`) le calcule encore.
- Le plateau de dés et le fil de jets de la télé n'appellent « critique » un 20 ou un 1 que si le module de la campagne a été
  lu (5e : libellé critique ; Starfinder 2e : `natural_always`). Module injoignable : rien de critique.
- Le DD, l'issue, le libellé et la source restent côté MJ jusqu'à la révélation, comme avant.

## Tests

- `tests/test_hidden_rolls.py` : tirage et issue, projection, aucune fuite par rôle sur REST, MCP et WebSocket,
  reprise, révélation, annulation, liste TV.
- `tests/test_hidden_rolls_systems.py` : Starfinder (+15 contre DD 15 : un 10 donne `critical_success`, un 1 donne
  `failure`), 5e inchangée, repli sans rpg-rules, aucun DD ni degré chez les joueurs avant la révélation, groupe.
- `tests/test_hidden_group_rolls.py` (lot 4) : règle lue dans le catalogue de rpg-rules, issue de groupe, jet de groupe
  à 3 joueurs sans fuite par REST, MCP et WebSocket, détail complet côté MJ / console de l'hôte, joueur absent,
  annulation du groupe et d'un membre, rpg-rules indisponible, cibles et rejeu.
- `tests/test_hidden_group_rolls_browser.py` : parcours du jet de groupe (MJ, console de l'hôte, joueur à 390 px).
- `tests/test_hidden_rolls_browser.py` : parcours navigateur du MJ (jet secret, jet demandé, issue narrée,
  révélation, annulation), de l'hôte, du joueur à 390 px (indicateur, jet, rappel, reconnexion, révélation) et de
  la TV.
