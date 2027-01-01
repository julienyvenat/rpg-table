# Moteur de règles à la table — lot 9

Source : CDC « Moteur de règles exploitable par des routines » v1.0, validé le 25/11/2026 (RM-1 à RM-31).
Le contrat appelé est celui de rpg-rules (`docs/resolution-contract.md` dans rpg-rules).

## Principe

La table ne connaît aucune règle de jeu. Pour chaque action, elle :

1. construit le **contexte complet** (RM-2) depuis son état : phase (`combat` ou `out_of_combat`), round, tour
   actif, horloge en secondes, grille de la carte, et une créature par jeton (position, emprise, états actifs,
   concentration, PV des PNJ). Elle y ajoute l'extrait de fiche de chaque PJ, lu chez rpg-characters
   (`GET /api/v1/characters/{id}/rules-context`), et le stat block SRD de chaque PNJ lié dans le codex
   (`data.stat_block.base.ref`). Ces profils sont lus ensemble, une fois par PNJ. Eux et les règles maison
   (zones, distances) attendent le codex 2 s au plus par action : au-delà, ou s'il est injoignable, la table reprend le
   dernier profil connu dans cette campagne, sinon elle s'en passe, et les règles maison laissent la place aux réglages
   standard (journal : `codex.last_known`, `codex.unavailable`).
   La lecture lente finit en arrière-plan et sert à l'action suivante (`rpg_table/last_known.py`) ;
2. appelle `POST {rules}/api/v1/editions/{édition}/resolve` ;
3. pour une réponse `roll_required`, **lance elle-même** les dés demandés (tirage serveur enregistré comme tout
   jet de la table, journalisé au hub, avec le bonus que rpg-rules a donné — `modifier` d'un test d20, `bonus` des
   dégâts — et un motif lisible, « Sauvegarde de Force · Brunhild », jamais l'identifiant du jet ; un jet public ne
   nomme que les personnages, une créature n'est nommée que dans un jet du MJ : YVE-542) puis
   renvoie la même action avec les dés, jusqu'à quatre allers-retours
   (RM-5). Avec `dice: "manual"`, elle renvoie la liste des jets au joueur, qui saisit ses vrais dés (`rolls`) ;
4. applique les briques qui la concernent, puis transmet à rpg-characters la part de la fiche.

rpg-rules ne lance jamais de dés et ne garde rien (RM-2, RM-3). Si rpg-rules est injoignable ou refuse la demande,
la table produit un **renvoi au MJ** (`rules_unavailable`, `invalid_request`) : le tour n'est jamais bloqué (CDC §7).

## Ce que la table applique

| Brique reçue | Effet à la table |
| --- | --- |
| `conditions` de la réponse | Liste complète des instances d'états de chaque créature modifiée, recopiée telle quelle sur le jeton (`token.rules.conditions`) |
| `outcome.damage`, `outcome.healing` | PNJ : PV du jeton (`token.rules.hit_points`) ; PJ : transmis à la fiche |
| `resource.spend`, `item.consume` | Transmis à la fiche (emplacement de sort ou de pacte, objet consommé) |
| `usage.consume`, `usage.recharge` | Compteur d'usages limités du jeton (`token.rules.usages`, RM-19) |
| `spell.cast` (concentration), `effect.breaks_concentration` | Concentration du lanceur |
| `outcome.fall` | Le jeton descend de `fall_meters` (altitude retirée au sol) ; dégâts et état à terre arrivent dans leurs briques |
| `effect.falls` | Une créature en vol tombe : la table résout aussitôt l'action `fall` (voir [battlemap.md](battlemap.md)) |
| `gm_referral` avec `referral.cast.effects` | La ressource du sort est quand même dépensée ; l'effet est tranché par le MJ |

Les autres briques sont informatives (jets, zone, aperçu) ou listées dans `unapplied` pour le MJ.
Les PV des PNJ partent du stat block (ou de la surcharge du codex) au premier dégât. Les joueurs voient les états
connus ou révélés des jetons visibles (`docs/conditions.md`) et les PV de leurs personnages ; les compteurs et les PV
des PNJ restent au MJ.

La consommation d'un objet n'est envoyée à la fiche qu'avec `confirm_consumption: true` dans l'action : c'est la
confirmation du joueur demandée par rpg-rules (`spell.confirmation`, RM-16).

## Horloge et temps (RM-21 à RM-23)

- `state.clock = {seconds, visible}` : horloge unique en secondes de jeu, visible par défaut ; le MJ peut la
  cacher, les joueurs reçoivent alors `seconds: null`.
- `POST /clock` (MJ) : `seconds`, `duration {amount, unit}` (convertie par rpg-rules), `activity {…}` (estimée
  par rpg-rules ; une estimation non validée revient en renvoi au MJ, sans avancer), `rest` (`short`/`long`)
  et `visible`. Après l'avance, rpg-rules dit quels états ont expiré (`expire_conditions`) ; ils sont retirés et
  listés dans `expired`. `ask_rest: true` signale une ellipse d'au moins un repos court hors combat : l'interface
  propose alors le repos (décision de Julien du 24/11).
- Repos (PI-9, refonte v1.2) : `rest` seul est une action du MJ qui avance l'horloge de la durée publiée par le
  paquet de règles (`short_rest`, `long_rest`), puis liste les états expirés (`expired`) et ceux que le repos
  termine (`ended`). Avec `seconds: 0`, le repos est pris dans le temps déjà écoulé (réponse à `ask_rest`). Si le
  paquet ne publie pas la durée, la réponse est un renvoi au MJ, sans avancer.
- Au changement de tour (`combat/next`, `combat/end-turn`), la table avance l'horloge d'un round (durée publiée par
  le paquet de règles), signale `turn_end`/`turn_start` à rpg-rules (sauvegardes répétées lancées par la table),
  puis retire les états expirés. Cet enchaînement produit l'événement d'état `rules.turn` et n'échoue jamais le tour.

## Renvois au MJ et console de l'hôte (RM-3, RM-11, RM-31)

Chaque renvoi pendant la partie (hors `apply: false`) est enregistré : raison, libellé, sort ou recette,
texte de la règle (borné à 4 000 caractères par règle), version du catalogue. Le MJ le tranche ; la décision
est enregistrée et diffusée (`rules.referral`, visibilité MJ). La **console de l'hôte** (partie avec MJ IA) liste
ces renvois en lecture seule, pour savoir quelles règles restent à traduire. La vue MJ y ajoute la décision.

## API

| Route | Rôle | Corps |
| --- | --- | --- |
| `POST /resolve` | MJ ; joueur pour une action dont `user` est son PJ visible | `operation_id`, `expected_version`, `action` (contrat rpg-rules), `rolls`, `dice` (`server`/`manual`), `apply`, `visibility`, `catalog_version`, `lang`, `attack` (dégâts d'une attaque touchée, voir [Jets en un clic](one-click-rolls.md)) |
| `GET /referrals` | MJ et hôte | `status` (`open`/`decided`/`dismissed`), `limit`, `offset` |
| `POST /referrals/{uuid}/decision` | MJ | `operation_id`, `decision`, `status` (`decided`/`dismissed`) |
| `POST /clock` | MJ | voir « Horloge » |

Réponse de `/resolve` : `outcome`, `rules` (réponse complète de rpg-rules, avec `catalog.version`), `server_rolls`,
`applied`, `unapplied`, `sheets` (état de la mise à jour de chaque fiche), `version`, `resolution_id` et, pour un
renvoi, `referral_id`. Une même opération rejouée rend la même réponse sans relancer de dé ni réappliquer.
Pour un joueur, le contexte ne contient que les jetons qui lui sont visibles.

Outils MCP équivalents : `resolve_rules`, `list_referrals`, `decide_referral`, `advance_clock`.

Pose, visibilité et révélation des états sur les jetons : voir [conditions.md](conditions.md).

## Déploiement

- `TABLE_RULES_ORIGIN` : origine de rpg-rules (déjà présente).
- Délégation du service `table` au hub : ajouter `characters:state` à l'audience `rpg-characters`
  (`register-service-client table --grants`) pour que la table retire emplacements et objets consommés.
- Migration de base automatique en version 11 (tables `rulesresolution` et `rulesreferral`).

## Limites connues

- Les règles maison (lot 8, rpg-codex) ne sont pas encore transmises : `house_rules` est vide.
- La projection d'initiative de rpg-characters couvre les niveaux 1–2 : un PJ de plus haut niveau joue ses sorts
  hors combat ou par le MJ, sans entrer dans l'ordre d'initiative.
- Univers sans système de règles (R-4 : édition inconnue de rpg-rules, fiche `sheet_mode: "text"` sans `derived`) :
  la table se prépare et se joue (chat, dés, carte, horloge en secondes, groupe sans PV calculés) ; `POST /resolve`
  et les durées en unités de règles deviennent des renvois au MJ (`rules_unavailable`), `POST /combat/start` refuse
  en 422 `insufficient_data` (pas d'initiative sans mécanique).

## Vérification

- `tests/test_rules_engine_real.py` : session de bout en bout avec les vrais services et un MJ humain : Boule de
  feu au niveau 4 (dés de la table) puis au niveau 3 (vrais dés), emplacements retirés de la fiche, épuisement par
  niveaux, état à durée expiré au round suivant, sort non traduit renvoyé au MJ puis tranché, rpg-rules arrêté.
- `tests/test_rules_engine.py` : double HTTP de rpg-rules (contexte, idempotence, droits des joueurs, horloge cachée,
  compteurs, renvois, fin des états au round).
- `tests/test_text_sheet_universe.py` : édition inconnue et fiche texte seule, préparation et jeu (R-4).
- `tests/test_rules_browser.py` : console de l'hôte en lecture seule, décision du MJ, horloge et repos, horloge cachée
  côté joueur. Capture : `docs/proofs/lot9/host-console-referrals.png`.
- Le MJ IA factice est vérifié dans rpg-gm-agents (`tests/test_rules_engine_real.py`).
