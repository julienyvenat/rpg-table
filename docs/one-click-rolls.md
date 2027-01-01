# Jets en un clic (CDC Jets en un clic, lots 1 et 2)

Le joueur lance depuis l'onglet Fiche (tests, sauvegardes, compétences ; présent en narration, exploration et combat,
YVE-542) et l'onglet Combat (attaques d'arme et de sort) de son téléphone, en un geste, au dé de la table ou au vrai dé.
La table ne calcule aucune règle. Hors narration, l'inventaire est dans l'onglet Fiche. Un jet de sauvegarde se nomme
« Sauvegarde de Force », un test de caractéristique « Test de Force » (bouton, jet en cours, motif envoyé).

## Jets de la fiche (JU-1)

`GET /api/v1/sessions/{id}/roll-options?token=token/<uuid>&lang=fr` relaie `GET /api/v1/characters/{id}/roll-options`
de rpg-characters (contrat : `rpg-characters/docs/character-table-flow.md`) pour le personnage du jeton : à son joueur
ou au MJ seulement (403 sinon, 422 pour un jeton qui n'est pas un personnage). Fiche injoignable :
`{available: false, checks: [], attacks: []}`, la partie continue.

Réponse : `{available, token, character_version, checks[], attacks[], …}`.

## Mode de dés mémorisé (JU-6)

- `GET /api/v1/sessions/{id}/dice-mode` → `{campaign, mine, effective}` ; `server` (dés de la table) ou `manual`
  (vrai dé), `server` par défaut, `mine` `null` tant que le joueur suit la campagne.
- `PUT /api/v1/sessions/{id}/dice-mode` `{scope: "campaign", mode}` : MJ seulement ;
  `{scope: "me", mode}` : chacun pour lui, `mode: null` pour revenir au réglage de la campagne.

Gardé au serveur (table `dicemodesetting`, additive), par campagne et par sujet : le même choix sur tous les
appareils. La télé n'y a pas accès.

## Déroulé d'un jet

1. Le bouton envoie `POST /resolve` avec `dice: "manual"` et sans dés : rpg-rules renvoie le jet demandé, son mode
   proposé (`mode`) et sa raison (`advantage_sources`, `disadvantage_sources`, rendue par `notices`), sans rien tirer.
   Un test ou une sauvegarde part sans DD (le MJ tranche avec le total) ; une attaque porte le bonus de la fiche en
   `modifier` et la portée de son arme (`range`).
2. Rien de proposé et dés de la table : le jet part aussitôt (un seul geste). Sinon le joueur garde la proposition ou
   la corrige d'un geste (normal, avantage, désavantage), et le jet part avec `roll_mode` sur le lanceur.
3. Vrai dé : le joueur tape un chiffre, deux en avantage ou désavantage ; un jet d'autre dé (dégâts, soins) demande le
   total des dés. Une valeur impossible (23 sur un d20) est refusée avec son message avant tout envoi ; le moteur la
   refuse aussi (JU-8).
4. Moteur injoignable (ou incapable de trancher) : la table tire le total brut (`POST /rolls`, `1d20+bonus`, `adv`/`dis`,
   faces tapées au vrai dé) ; le MJ tranche.

La valeur de la CA de la cible ne part jamais vers un joueur : `target: {kind: "ac"}` sans `value` dans ce qu'il reçoit
(résultat, rejeu), le MJ la voit (JU-9). Le formulaire « Jet d'attaque » reste dans l'onglet Combat pour l'exception de
portée accordée par le MJ (MD-13).

## Attaque puis dégâts (lot 2 : JU-9, JU-10, JU-12, JU-14)

1. Le joueur choisit sa cible puis son arme : l'attaque (`attack_roll`) se déroule comme un jet ci-dessus. Le joueur ne
   reçoit que « Touché » ou « Raté », avec son dé et son total : ni la CA, ni la marge.
2. Si l'attaque touche, le bouton des dégâts s'allume (arme dont la fiche donne `damage`). Il envoie `POST /resolve`
   avec `action: {kind: "damage", user, label, damage}` (les dégâts de la fiche) et `attack: "resolution/<id>"`,
   l'attaque enregistrée. La table vérifie que cette attaque a touché, qu'elle vient du même personnage et qu'elle n'a
   pas encore fait ses dégâts. Elle donne ensuite elle-même à rpg-rules la cible (`targets`) et le critique
   (`critical`) de l'attaque : le téléphone ne les fixe pas. Refus : `422` (action d'un autre type, `check`, `area`,
   autre cible, attaque d'un autre personnage, aperçu d'attaque `apply: false`), `404` (attaque inconnue dans la
   séance), `409` (attaque ratée, dégâts déjà faits). Un joueur ne fait pas de dégâts sans `attack` (`403`) ; le MJ si
   (piège, décision).
3. Dés de la table : un geste, les dégâts sont tirés et appliqués. Vrai dé : un aperçu (`apply: false`) rend le jet
   demandé ; le téléphone affiche « Lance 1d8 », ou « Critique : lance 2d8. » sur un coup critique (le nombre de dés
   vient de rpg-rules, variante `max_plus_roll` comprise). Le joueur tape le total de chaque jet demandé (`{id, total}`, hors bornes refusé).
4. Les dégâts s'appliquent à la cible comme toute résolution : PV du jeton, ou de la fiche pour un personnage. Les PV
   d'une créature qui n'est pas un personnage restent au MJ : la copie du joueur n'a pas `hit_points` sur ses
   `outcome.damage` / `outcome.healing`, comme l'état qu'il reçoit.
5. Moteur injoignable : la table tire les dégâts bruts (`POST /rolls`) ; au vrai dé, le joueur tape chaque dé
   (`entered`). Le jet part au journal et au MJ, qui applique les dégâts.

Les dés de dégâts viennent de la fiche relayée au téléphone, comme le bonus d'attaque (lot 1) : la table ne les
revérifie pas.

Une attaque de sort n'a pas de bouton de dégâts : ses dégâts viennent du sort lancé.

## Demandes de jet du MJ (lot 3 : JU-2, JU-3, JU-7)

Les demandes passent par les jets cachés (`docs/hidden-rolls.md`) : `POST /hidden-rolls`, WebSocket `hidden_roll.create`,
MCP `hidden_roll` (MJ humain, MJ IA, Claude MJ par `gm_request_roll`).

- `check` (`skill/perception`, `save/dexterity`, `ability/strength`, mêmes clés que `roll-options`) : la demande vise le
  jet de la fiche. La table lit le bonus sur la fiche de chaque joueur (`roll-options` de rpg-characters) et en fait
  l'expression (`1d20+5`) ; fiche injoignable ou bonus inconnu : l'expression du MJ (`1d20` par défaut), le MJ tranche.
- « Perception pour tout le monde » : `kind: group` + `check`, chaque joueur coché (« Tous les joueurs ») ; la
  difficulté est facultative pour une demande ou un groupe : sans elle, pas d'issue, le MJ reçoit les totaux et tranche.
- Sur le téléphone, le bouton du jet demandé s'allume dans l'onglet Fiche (section ouverte d'office) ; le toucher répond
  à la demande avec le même déroulé que le lot 1 (mode proposé par le moteur, gardé ou corrigé, vrai dé tapé).
  Le rappel « Le MJ te demande un jet » répond aussi en un geste, ou avec les chiffres du vrai dé en mode vrai dé.
- Réponse : `POST /hidden-rolls/{id}/roll` (`hidden_roll.roll`, MCP `roll_hidden_request`) avec `mode`
  (`normal`, `advantage`, `disadvantage` : d20 seulement) et `entered` (faces lues ; deux en avantage). Valeur impossible
  ou mauvais nombre de faces : 422, rien n'est tiré.
- `secret: true` (demande ou groupe) : le joueur touche, la table tire le dé sans `roll.result` public ni journal public ;
  joueurs et télé ne reçoivent ni `result` ni `roll_id` avant la révélation (JU-3). Un joueur ne tape jamais le dé d'une
  demande secrète (422 `secret_die_typed_by_gm`).
- Vrai dé et jet secret (JU-7) : le MJ humain lance son dé et le tape, sur une demande secrète
  (`…/roll` avec `entered`, panneau « Jets cachés » : « Taper le dé ») ou sur son propre jet secret (`kind: secret` +
  `entered`, « Ton vrai dé »). Le téléphone du joueur en mode vrai dé affiche « Le MJ lance ton dé ».
- Une demande secrète touchée depuis la fiche garde le mode proposé par le moteur (rien n'est montré au joueur que
  « Jet secret envoyé au MJ »). Le dé part en visibilité MJ : comme pour tout dé du MJ, les autres écrans, y compris
  le téléphone de celui qui a touché, voient brièvement « Le MJ lance les dés… ».
- Seul le MJ **humain** tape un vrai dé : `entered` d'un jet secret est refusé au MJ IA (422), son dé est tiré par la
  table. Avec un MJ IA, un joueur en mode vrai dé touche donc sa demande secrète et la table lance.
- Le MJ IA (outil `hidden_roll` de rpg-gm-agents) fixe toujours une difficulté citée pour une demande (IA-1) ; seul le
  MJ humain et Claude MJ peuvent demander un jet sans difficulté.
- Le MJ IA reçoit le résultat par son tour `hidden_roll` (texte sans total pour une demande secrète) ou, pour Claude MJ,
  par `gm_wait_for_event` ; il lit le total dans sa liste des jets cachés.

## Télé, journal et correction (lot 4)

- Télé (JU-16) : chaque jet public s'affiche quelques secondes avec le chiffre du dé, le bonus et le total (icône du vrai
  dé ou du dé virtuel) ; un jet corrigé remplace l'affichage. Les jets secrets du MJ n'y arrivent pas.
- Journal (JU-17) : tous les jets, au dé de la table comme au vrai dé, y vont ; `data.source` (`manual` ou `server`) donne
  l'icône dans la page du journal du hub. Le texte de l'entrée donne le motif et le détail :
  « Sauvegarde de Force · Brunhild : 14 + 5 = 19 » (YVE-542).
- MJ (YVE-542) : « Derniers jets » en haut de son écran (les quatre derniers jets des autres, secrets marqués 🔒) et le
  jet qui arrive, quelques secondes en bas à gauche, avec le même détail que la télé.
- Correction (JU-15) : bouton « Corriger » sur le jet du fil du récit, pour son auteur et pour le MJ ; détail dans
  `docs/dice.md`.
