# Jets en un clic (CDC Jets en un clic, lot 1)

Le joueur lance depuis l'onglet Fiche (tests, sauvegardes, compétences) et l'onglet Combat (attaques d'arme et de sort)
de son téléphone, en un geste, au dé de la table ou au vrai dé. La table ne calcule aucune règle.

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
portée accordée par le MJ (MD-13) ; l'enchaînement attaque → dégâts est le lot 2.

## Télé, journal et correction (lot 4)

- Télé (JU-16) : chaque jet public s'affiche quelques secondes avec le chiffre du dé, le bonus et le total (icône du vrai
  dé ou du dé virtuel) ; un jet corrigé remplace l'affichage. Les jets secrets du MJ n'y arrivent pas.
- Journal (JU-17) : tous les jets, au dé de la table comme au vrai dé, y vont ; `data.source` (`manual` ou `server`) donne
  l'icône dans la page du journal du hub.
- Correction (JU-15) : bouton « Corriger » sur le jet du fil du récit, pour son auteur et pour le MJ ; détail dans
  `docs/dice.md`.

## Télé, journal et correction (lot 4)

- Télé (JU-16) : chaque jet public s'affiche quelques secondes avec le chiffre du dé, le bonus et le total (icône du vrai
  dé ou du dé virtuel) ; un jet corrigé remplace l'affichage. Les jets secrets du MJ n'y arrivent pas.
- Journal (JU-17) : tous les jets, au dé de la table comme au vrai dé, y vont ; `data.source` (`manual` ou `server`) donne
  l'icône dans la page du journal du hub.
- Correction (JU-15) : bouton « Corriger » sur le jet du fil du récit, pour son auteur et pour le MJ ; détail dans
  `docs/dice.md`.
