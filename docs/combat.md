# Combat autoritaire — tâche 06

Sous `/api/v1/sessions/{uuid}` : POST `/combat/start` reçoit operation_id UUID,
expected_version et token_ids (1..200 identifiants canoniques token/UUID uniques).
POST `/combat/next` et `/combat/end` reçoivent opération/version. Le MJ courant
et table:write sont requis ; REST, WS combat.start/next/end et MCP
start_combat/next_turn/end_combat appellent la même autorité.

Chaque paramètre est lu avant le premier dé. PJ : fiche characters du contexte
campagne/univers/édition et snapshot combat schema_version1, version de fiche,
capabilities et catalogue épinglé. PNJ : codex:npc, stat_block.base de la même
édition, resolved_rules provenant de rules ; initiative.mod et speed.walk.
Valeur absente/non finie/non supportée :422 insufficient_data, aucun bonus0 ni
vitesse30ft inventés. Le périmètre characters13 est explicite (fighter/wizard
niveaux1–2, conditions/choix non couverts indisponibles). Le moteur table ne
recalcule pas les passifs ni les sorts, PV ou conditions.

Initiative : un d20 serveur par combattant, bonus sourcé, tri total décroissant,
puis bonus décroissant, puis token_id stable. Natural20/1 restent des étiquettes
du reçu de dé ; aucun succès/échec automatique ni priorité au-delà du total.
Les dés bruts, reçus, événements séquencés et outbox du journal hub sont commités
dans la même transaction que l'état de combat. Erreur/rollback n'émet rien.
Le retry de start rend le même reçu sans nouveau dé, next n'avance pas deux fois.

Participants (YVE-543) : le refus `422 insufficient_data` de start liste dans `error.details` **chaque** pion en cause
(`{token_id, reason}`), pour que le MJ les écarte d'un coup. GET `/combat/readiness` (MJ seul, pions cachés compris)
répond `{items: [{token_id, ready, reason}]}` : `reason` vaut `insufficient_data` (ni fiche ni bloc de statistiques
utilisable) ou `rules_unavailable` (source injoignable pour le moment). En mode combat, l'écran du MJ ouvre en haut
« Qui combat ? » : un pion sans statistiques y est signalé et décoché, chaque pion a « Retirer » (après confirmation,
`token.delete`), chaque refus s'affiche en français sous le bouton utilisé ; après « Terminer le combat », un bouton
ramène au mode d'avant le combat.

Snapshot combat : round>=1, active_token_id, order avec initiative/bonus/roll_id,
source_ref et provenance, moved_ft (budget déjà dépensé du seul jeton actif).
Next avance ; le rebouclage incrémente round et remet le budget à zéro. Retirer
un combattant avant l'actif ne change pas le tour ; retirer l'actif passe au
suivant, et le dernier retrait termine le combat. End conserve carte et positions.
PUT /state ne peut ni forger ni remplacer le combat : utiliser ces commandes.

Déplacement narratif libre dans la grille. En combat, joueur seulement son PJ
public actuellement assigné et actif. Coût Chebyshev de chaque segment, cumulé
par tour ; distance_per_cell en ft, ou mètres convertis avec `grid.zones.meters_per_foot` du
module de la campagne (YVE-506 ; 0,3 m/ft, 1,5 m pour 5 ft, si le module ne répond pas, comme l'outil « Mesurer »). Vitesse
relue depuis la vraie source avant chaque déplacement ; zéro interdit tout pas.
Budget dépassé :409 movement_exceeded ; hors tour :409. Pendant le glissement,
la carte affiche la distance parcourue et le déplacement restant (MD-4, MD-6, voir
measures.md). Aucun pathfinding,
collision, diagonale alternée, Dash ou réaction automatique. Le MJ peut envoyer
explicitement override_speed=true : placement libre, sans budget consommé, marqué
state.updated.payload.change={type:token.move,placement_gm:true}. Ce flag est
interdit aux joueurs, y compris en narration.

Joueur déconnecté pendant son tour (messages guidés, lot 2) : tour en pause, puis passé par la table au bout du
délai de l'hôte (`combat.turn_passed`), voir [guided-messages](guided-messages.md#lot-2--images-et-voix-reconnexion-pause-du-tour-me-12-à-me-14).

Une absence du roster enlève immédiatement les droits de mouvement, sans effacer
le jeton et son propriétaire déjà vérifié. Le MJ peut avancer/terminer malgré une
déconnexion. La création d'un nouveau PJ exige toujours l'assignation courante ;
les mutations relisent la véritable fiche. Aucun propriétaire mémorisé ne sert
à autoriser une écriture joueur.

Projection : ordre et dés des jetons cachés exclus des vues joueur. Si l'actif
est caché, active_token_id=null et moved_ft=0. Les données complètes de provenance
restent au MJ ; le joueur reçoit l'édition et les métadonnées légales, sans choix
privés de fiche ni référence du stat-block secret. Historique, reconnexion, MCP
et livraison WS appliquent la même projection. Chaque jet est une seule entrée
hub, sous le même event_id/roll_id et visibilité public/gm que le reçu table.

## Économie d'action (CDC Direction artistique, CB-DA-5 ; CDC Systèmes de règles multiples, SR-12)

Les pastilles viennent du module de règles de la campagne (`per_turn` de la facette
`action_economy` de rpg-rules) : identifiant, nombre par tour, moment d'usage (`own_turn` ou
`any_time`) et libellé. En 5e : `action`, `bonus` et `reaction`, une de chaque.
`combat.spent` = `{token_id: [identifiant de pastille, …]}` : ce qu'un combattant a déjà utilisé
(un identifiant répété autant de fois que de pastilles utilisées).
POST `/combat/spend` (WS `combat.spend`, MCP `spend_action`) : operation_id, expected_version,
token_id (UUID nu), resource (identifiant de pastille), used (défaut true ; false rend une pastille
touchée par erreur). Pastille inconnue du module : 422 ; `own_turn` hors du tour du combattant :
409 ; au-delà du nombre par tour : sans effet ; module illisible (rpg-rules injoignable, texte
seul) : 503 `rules_unavailable`.
Le MJ marque n'importe quel combattant ; un joueur seulement son PJ public assigné (sinon 403).
Au début du tour d'un combattant, ses pastilles reviennent (rebouclage compris) ; un
combattant retiré perd son entrée. La table n'applique aucune règle : elle garde ce que le
joueur ou le MJ déclare, et la projection joueur ne garde que les jetons visibles.

## Module de règles de la campagne (CDC Systèmes de règles multiples, lot 2, SR-3)

GET `/api/v1/sessions/{id}/rules/module?lang=` (tout membre, observateur compris) : ce que la
table lit dans le module de l'édition de la campagne (`GET /api/v1/editions/{e}/module/{facette}`
de rpg-rules, en cache 300 s) : `per_turn`, `movement`, `rests` (`id` envoyé au moteur, `unit` de
durée), `dice`, `modes`, `degrees`, `natural_results`, `abilities` (libellé, abréviation),
`skills`, `coins` (valeur en plus petite pièce, nom, abréviation), `change` (pièces d'affichage
d'un prix), `meters_per_foot`. `available: false` en texte seul ou si rpg-rules ne répond pas :
l'interface n'affiche alors ni pastilles ni repos. Un repos (`POST /clock`, `rest`) doit être
un `id` de `rests` (sinon 422) ; sa durée est celle de son `unit`.

Lot 4 (Starfinder 2e, SR-12, SR-13) : la vue ajoute `saves` (sauvegardes propres au module,
Vigueur / Réflexes / Volonté) et `natural_always` (résultat naturel valable pour tous les tests
du module, ex. « 20 naturel : un degré de mieux » ; vide en 5e, où le critique ne vaut que pour
l'attaque). L'interface en tire :

- les modes de jet proposés (`modes`) : aucun bouton Avantage / Désavantage si le module n'a que
  `normal` ;
- les bornes du vrai dé (`dice.faces`) ;
- le nom du degré de réussite rendu par rpg-rules (`degree` de l'effet, libellé de `degrees`), à
  la place de « touché / raté » ;
- les sauvegardes du jet avec les règles (`saves`) ;
- le libellé d'un 20 ou d'un 1 naturel sur le plateau de dés (`natural_always`).

Les pastilles suivent `per_turn` (trois actions et une réaction en Starfinder 2e).

Ce qui suppose encore la 5e (liste de `rpg-rules/docs/systemes-de-regles.md`) :
- jets cachés (modes avantage / désavantage, réussite binaire) ;
- initiative `1d20` ;
- jet brut quand la fiche est injoignable ;
- vision dans le noir ;
- compétences de marchandage et de crochetage.

Coût d'un déplacement en mètres et formes de zones : 0,3 m par pied et formes de repli ne servent plus que si
rpg-rules ne répond pas ; le module donne sa conversion (`grid`) et ses formes, libellées par
`labels["shape/<forme>"]` (YVE-506, en 5e aussi : « Cône » au lieu de `cone`). L'outil Mesurer, les portées
(`measures.py`, `ranges.py`) et l'affichage de la vitesse (`metres()` de `TurnEconomy.tsx`) gardent 0,3 m par pied,
la valeur des deux modules publiés.

Migration5 ajoute combat=null aux états historiques. L'ancienne phase combat
advisoire de la v04 (sans initiative) est remise en narrative, avec incrément de
version ; carte, jetons, événements et dés sont préservés. Les empreintes des
anciennes opérations narratives et de déplacement sont conservées. Aucun worker
ou client n'est connecté pendant l'upgrade au démarrage.

Validation : tests/test_combat.py (transactions, données manquantes, tri/round,
projection, budgets, revalidation de droits, migration et refus de forge),
tests/test_combat_real.py (vrais hub/characters/codex/rules/media et journal).
Le harness crée/rattache la fiche et l'assigne via API ; aucun SQLcampaign_ref,
aucun bonus/vitesse seedés. Seul le fournisseur d'image est synthétique.
Dépendances : characters13/14 et hub13 ; données et audience/scopes réels.
