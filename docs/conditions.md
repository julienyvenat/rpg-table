# États sur les jetons — lots 1 à 4

Source : CDC « États sur les jetons » v1.0, validé le 27/11/2026 (ET-0 à ET-14). Le contrat appelé est celui de
rpg-rules (`docs/resolution-contract.md`, « États » et « Catalogue des états »). Le lot 5 (outils du MJ IA) est dans
rpg-gm-agents.

## Principe (ET-0, ET-2)

La table ne connaît aucun état. Pour poser un état, elle envoie `apply_condition` à rpg-rules avec le contexte complet
(lot 9, `docs/rules-engine.md`). rpg-rules applique la sauvegarde de la cible, les immunités de la créature et de son
stat block, le cumul et les états inclus. La table lance le dé demandé, ou transmet le vrai dé du joueur, puis recopie
les instances renvoyées. Noms, textes, effets, caractéristiques de sauvegarde et durée du round viennent du catalogue
de rpg-rules (`GET …/resolution/conditions`). La table le garde 5 minutes en cache : une définition changée dans les
règles change la table sans redémarrage.

## Données (CDC §9)

`token.rules.conditions` garde les instances telles que rpg-rules les renvoie. `token.rules.condition_meta` est indexé
par instance (`instance`, ou `id#source` pour une pose manuelle pas encore vue par rpg-rules) et n'est jamais envoyé à
rpg-rules :

| Champ | Rôle |
| --- | --- |
| `condition`, `source` | État et créature source |
| `visibility` | `known` (posé par un joueur ou annoncé par le MJ), `hidden` (MJ seul), `revealed` |
| `posed_by` | `player`, `gm`, ou `rules` (état apparu pendant une routine) |
| `round`, `clock` | Round et horloge de la pose |
| `manual` | Posé par le MJ sans rpg-rules (jamais envoyé aux joueurs) |

Une nouvelle instance hérite de son état parent (états inclus) ou de l'instance dont elle persiste. Sinon, elle reprend
l'entrée d'une instance disparue de même état et même source (pose manuelle reconnue par rpg-rules, durée remplacée).
À défaut, elle prend la pose de l'action en cours. Un état qui apparaît pendant une routine sans pose (round, horloge,
repos) reste caché jusqu'à ce que le MJ le révèle. La fin d'un état est tracée par le journal (`rules.applied`,
`rules.turn`, `conditions.changed`).

## Visibilité (ET-10 à ET-12, CDC §7)

- Un joueur pose toujours un état connu, sans niveau ni durée imposés (403) : ce réglage revient au MJ. Le MJ
  choisit : une résolution publique (`visibility: public`) annonce l'état, une résolution MJ (`visibility: gm`) le
  cache. Le jet de sauvegarde d'une pose cachée est lui aussi caché, comme les sauvegardes répétées d'un état caché
  (`repeat_save:<créature>:<instance>`), et le changement d'état d'une résolution cachée n'arrive aux joueurs que
  sous la forme `{type}`.
- Un état inclus dans un état caché reste caché, et ne se révèle pas seul (409) : sa clé nomme son parent. On révèle
  le parent, ses états inclus suivent. Quand l'horloge est cachée, l'heure de pose (`clock`) n'est pas envoyée.
- La projection joueur et TV (REST, WebSocket, journal, MCP) retire les instances cachées et leurs méta-données. Le
  changement `rules.turn` ne cite pas la fin d'un état caché.
- La réponse de rpg-rules rendue à un joueur est expurgée : pas d'instance cachée, ni de texte de règle d'un état
  caché, et un état caché cité comme source d'avantage ou de désavantage devient `hidden`. Le mode du jet reste, sa
  cause cachée non. L'état que le joueur a lui-même demandé n'est jamais expurgé. L'expurgation couvre aussi les
  règles citées (`rules`) et les chemins qui nomment une instance cachée (`referral.missing`). Un état connu porté par
  un jeton du seul MJ est traité comme caché : il n'est nommé ni aux joueurs ni à la TV.
- Risque accepté : un joueur qui pose un état que la cible porte déjà en secret, sous la même clé d'instance (état
  sans source dans sa clé), peut le deviner si rpg-rules garde l'instance existante ; si rpg-rules la remplace,
  l'état devient connu, car le joueur l'a posé.
- Risque accepté : quand un état caché change un jet public (désavantage, échec d'office), le joueur voit le mode du
  jet, pas sa cause.
- Le MJ et la console de l'hôte voient tout.

## API

| Route | Rôle | Corps |
| --- | --- | --- |
| `GET /conditions/catalog?lang=` | Tout participant | — ; réponse `available`, `conditions` (`id`, `name`, `text_md`, `executable`, `effects`, `end_triggers`), `abilities`, `round_seconds` |
| `POST /conditions` | MJ ; joueur avec `source` = son personnage visible | `operation_id`, `expected_version`, `target`, `condition`, `source`, `level`, `save {ability, dc}`, `end_triggers`, `label`, `visibility` (`known`/`hidden`, MJ), `dice`, `rolls`, `manual` (MJ), `lang` |
| `POST /conditions/reveal` | MJ | `operation_id`, `expected_version`, `token_id`, `instance` |
| `POST /conditions/remove` | MJ | idem, `manual` pour retirer sans rpg-rules |

`POST /conditions` répond comme `/resolve` (`outcome`, `rules`, `server_rolls`, `applied`…) ; une sauvegarde réussie
porte la note `saved`, une immunité la brique `effect.condition_immunity`. Si rpg-rules ne répond pas, la pose devient
un renvoi au MJ (`rules_unavailable`) et le tour continue. Le MJ décide alors avec `manual: true` : l'état est écrit
au minimum du contrat (`id`, `source`, horloge, round), et rpg-rules le reconnaîtra au prochain appel. Une pose
manuelle remplace l'état de même identifiant et de même source, ou celui dont la clé ne porte pas de source (cumul
par niveaux ou version la plus forte) : deux enregistrements de la même instance bloqueraient les appels suivants. Les
instances d'autres sources restent (cumul des règles). Un retrait
rejoué avec le même `operation_id` rend le reçu enregistré. Une pose, une révélation, une concentration rompue ou une
avance du temps rejouée avec le même `operation_id` et la même commande rend aussi son reçu, même si `expected_version`
a changé entre-temps (le MJ IA relit la version avant de rejouer son tour) ; une autre commande sous le même
`operation_id` reste un conflit (409).

Outils MCP : `list_conditions`, `pose_condition`, `reveal_condition`, `remove_condition`, `end_concentration`,
`list_due_conditions` (mêmes droits, même autorité).

## Effets sur les jets (lot 3, ET-4 à ET-6)

- rpg-rules applique les effets des états à chaque test d20 : mode (avantage, désavantage) et ses causes, échec
  automatique, modificateurs (épuisement), coup critique. La table ne fait que le dire. Chaque réponse de `/resolve` (et
  de `POST /conditions` avec sauvegarde) porte `notices` : un élément par jet, avec `roll`, `creature`, `mode`,
  `effects` (`kind`, `sources`, `value`), `dice` (`count`, `keep`), `reroll`, `kept` et `message`, par exemple
  « Désavantage appliqué : Empoisonné ; dés 15 et 4 : 4 gardé (le plus bas) ». Les noms viennent du catalogue des
  règles. Les messages sont en français ou en anglais (`lang`). L'événement `rules.resolved` les diffuse à la table.
- **Vrais dés** (`dice: manual`) : quand un état impose un second dé, le message le demande (« relance ton dé et saisis
  le second résultat »). Si le joueur n'envoie qu'un dé pour un jet qui en demande deux, la table ne renvoie pas une
  erreur : elle répond `roll_required` avec `reroll` (`id`, `entered`, `count`, `keep`), et l'interface redemande le
  second dé. rpg-rules garde le plus haut ou le plus bas, et la table l'indique.
- Une cause cachée reste cachée : le joueur lit « Désavantage appliqué : état caché ». Le MJ lit le nom de l'état.
- **Vitesse** (ET-6) : en combat, le déplacement d'un jeton qui porte un état suit les briques `effect.speed` décrites
  par rpg-rules (`describe_conditions` : `set`, `delta`, `per_level`). Si rpg-rules ne répond pas, la vitesse de base
  s'applique et le tour continue. Les autres briques (impossibilité d'agir, CA…) sont décrites dans le détail de l'état
  et appliquées par rpg-rules aux jets ; ce qui n'entre dans aucune brique reste au MJ.
- Interface : « Jet d'attaque » (onglet Combat) et « Jet depuis la fiche » (sauvegarde, test de caractéristique) du
  joueur, « Jet avec les règles » du MJ. Le joueur choisit les dés de la table ou ses vrais dés (mémorisé sur
  l'appareil). Le bonus d'attaque est saisi : la fiche ne calcule pas encore les attaques d'arme.

## Durées et fin (lot 4, ET-7 à ET-9)

- **Rounds** : à chaque changement de round, l'horloge avance d'un round (durée publiée par les règles) et rpg-rules
  retire ce qui a expiré (`rules.turn`). Les déclencheurs de début et de fin de tour et les sauvegardes répétées
  suivent les règles.
- **Concentration rompue** : `POST /concentration/end` (`operation_id`, `expected_version`, `token_id`) signale
  `concentration_ended` à rpg-rules, qui retire les états qui en dépendent, sur toutes les créatures. Le MJ, ou le
  joueur du lanceur, la déclare (sauvegarde ratée, abandon). La concentration du jeton est effacée. Un joueur ne voit
  dans la réponse ni les jetons cachés ni les états cachés.
- **Repos** : `POST /clock` avec `rest` retire les états qui finissent au repos (`ended`).
- **Durées d'une heure ou plus** (ET-9) : quand l'horloge dépasse leur échéance, la table ne les retire pas. Elle les
  marque `due` dans `condition_meta` (jamais envoyé aux joueurs), les liste dans `due` (réponse de `/clock`) et envoie
  au MJ l'événement `conditions.due` (`items`, `clock`). L'heure est celle des règles (`convert_duration` de 1 `hour`).
  `GET /conditions/due` (MJ) les liste tant qu'ils sont actifs. Le MJ les retire (`/conditions/remove`) ou les garde.
  `hidden: true` marque une durée que les joueurs ne doivent pas connaître : état caché, ou jeton visible du seul MJ.
  Si rpg-rules ne donne pas son heure, chaque état arrivé à échéance par la durée est gardé et notifié de la même
  façon : aucun ne prend fin sans le MJ (§7).
  Une notification n'est envoyée qu'une fois par état. Les états inclus restent avec leur parent.
- Interface du MJ : panneau « Durées et concentration », avec Retirer, Garder et Rompre la concentration. Le joueur
  peut rompre sa concentration depuis l'onglet Combat.

## Interface

- Carte (MJ, TV) : une pastille par état sur le jeton, en pointillés si l'état est caché. Au toucher, le détail
  donne le nom, l'effet, la durée ou les rounds restants et la source. Le MJ peut aussi révéler ou retirer l'état.
- Fiche du joueur et onglet Combat : la liste de ses états, avec le même détail au toucher, et les états connus des
  cibles.
- « Poser un état » : MJ (cible, état, source, sauvegarde, caché) et joueur (depuis son personnage). Quand rpg-rules
  est injoignable, le MJ peut poser sans les règles.

## Vérification

- `tests/test_conditions_tokens.py` : double de rpg-rules qui lit les définitions d'états (sauvegarde réussie ou ratée,
  droits des joueurs, filtrage par rôle en REST, WebSocket et journal, réponse expurgée, cumul, définition changée,
  repli manuel, outils MCP).
- `tests/test_conditions_tokens_real.py` : vrais services, sauvegarde du stat block, immunité, état caché puis révélé,
  état inclus qui persiste.
- `tests/test_conditions_browser.py` : pastilles et détail au toucher, révélation, formulaire de pose (MJ et joueur),
  états sur la fiche. Captures : `docs/proofs/etats/`.
- `tests/test_conditions_rolls.py` (lot 3) : désavantage appliqué et signalé, vrai dé avec second dé demandé puis
  le plus bas gardé, cause cachée non nommée au joueur, échec automatique, malus, définition changée, vitesse.
- `tests/test_conditions_durations.py` (lot 4) : état en rounds retiré au bon round, concentration rompue, repos court
  et long, durée en heures notifiée au MJ et non retirée, outils MCP.
- `tests/test_conditions_rolls_browser.py` : vrai dé avec relance (captures `rolls-real-dice-second-die.png`), durées
  écoulées et concentration côté MJ (`rolls-gm-due-conditions.png`).
