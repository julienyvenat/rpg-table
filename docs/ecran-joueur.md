# Écran du joueur simplifié (YVE-547, lots 1 et 2)

Maquette validée par Julien le 01/01/2027 (écrans 2, 3 et 5 gauche au lot 1 ; 4 et 5 droite au lot 2). Frontend : `frontend/src/pages/PlayerView.tsx`.

- **Haut de l'écran : trois éléments** — ☰ (ou ← dans un écran ouvert depuis le menu), le nom de la partie avec son mode, la carte X.
- **Pas de barre d'onglets** : le récit est l'écran. En bas, le champ « Que fais-tu ? » (◉ pour dicter) et **un seul bouton doré**
  (« Envoyer » en narration, « Agir » en exploration et en combat). Avec un MJ IA, ce bouton agit par le MJ IA ; « 🔒 Au MJ
  seulement » écrit en privé au MJ ; le salon « # Hors-jeu » reste dans le fil et ne sollicite jamais le MJ IA.
- **Exploration** : Observer et Fouiller agissent d'un toucher ; « Aller vers… » et « Parler à… » remplissent le champ. « ◈ Carte »
  est une pastille à côté du lieu (exploration et combat seulement) ; ☰ « Carte » ouvre la même carte.
- **☰** (groupes « Mon personnage », « La partie », « Réglages et aide ») : Ma fiche et mes jets (heure du jeu en sous-titre ; les
  états et « Poser un état » y sont), Inventaire, Sorts et zones (zone d'effet, zones actives), Carte, Découvertes et lore, Carnet,
  Résumé de la séance, Chat vocal, Corriger le MJ (MJ IA), Réglages (audio privé, effets visuels, dictée directe, guide du hub),
  Comment jouer (tutoriel), Signaler un problème, Changer de partie, À propos de cette partie (fournisseur d'IA). En combat,
  la feuille de combat actuelle est dans le récit, en attendant le lot 2 (carte de tour).
- **Ce qui arrive vient dans le récit, en carte** : message privé (violet), jet demandé par le MJ (« Lancer Perception »), butin,
  marché, document remis au carnet, résumé de la séance précédente, MJ en pause / hôte aux commandes, nouvelle découverte, zone
  active (« Déplacer »), « c'est ton tour » dans une autre partie, connexion vocale faible.
- « En direct » et le voyant de santé n'apparaissent plus quand tout va bien (le voyant revient hors du vert) ; le bandeau rouge
  « Connexion perdue » est inchangé. Pendant un appel vocal, une pastille ◉ flotte au-dessus du champ pour couper son micro ;
  l'appel continue quand on change d'écran (`useVoiceChat` vit dans `PlayerView`).
- **Le récit reste monté** sous les écrans ouverts depuis ☰ : brouillon, message en attente de confirmation et position de lecture
  ne se perdent pas. L'écran ouvert est gardé au rechargement comme l'onglet l'était (`useKept`).
- **Audio privé** : tant que le joueur n'a pas répondu sur cet appareil, la question « Avez-vous un audio privé ? » est une carte
  du récit (deux choix, `PUT /private-audio`) ; le réglage reste ensuite dans ☰ Réglages. La table ne lit pas encore la valeur
  posée au hub (lot 5).
- **Signaler un problème** : au toucher sur l'entrée de ☰, le menu se ferme, la table attend une image, capture le récit
  visible, puis ouvre le formulaire avec cette capture (pas de seconde capture si l'écran est rechargé).

## Combat sur téléphone (lot 2, `components/TurnCard.tsx`)

- **Rangée d'hexagones** en haut (`InitiativeBar` en mode `compact`) : l'ordre d'initiative, le combattant qui joue en grand, « Round N »
  et « X joue » / « À vous de jouer ! » au-dessus ; un toucher sur un hexagone en donne le détail (nom, initiative). Le bloc
  « Initiative » du bas et « Derniers jets » ont disparu (chaque jet est déjà dans le récit).
- **À son tour, une seule carte « C'est ton tour »** : PV et CA, états, pastille de concentration seulement si elle est active,
  « 1 · Qui vises-tu ? » (les ennemis visibles avec leur distance ; le seul ennemi est déjà visé ; hors de portée = grisé, un toucher
  propose « Demander au MJ » de `Ranges.tsx`, et le bouton doré attend), « 2 · Avec quoi ? » (les armes de la fiche, puis « Autre… » qui
  montre les emplacements de sorts restants et les sorts ; un sort de zone ouvre aussitôt le gabarit de la zone — la carte sonde
  `POST /zones/template` —, tout autre sort devient l'attaque de sort avec sa propre portée), puis **un seul bouton doré
  « Attaquer <cible> »**. Aux vrais dés, il devient « Taper mon résultat ».
- **« Attaquer » lance tout de suite** (mêmes routes qu'avant : aperçu `apply: false` puis `POST /resolve`). Le résultat s'affiche en grand
  au-dessus de la carte (« 14 +5 = 19 », TOUCHÉ / RATÉ) ; dés de la table, les dégâts partent seuls dès que l'attaque touche ;
  aux vrais dés, le joueur tape le jet d'attaque puis le total des dégâts (« Dégâts 1d8 »). Les PV de la cible ne sont pas affichés :
  le serveur ne les donne pas aux joueurs (jdr-revue-fuites) ; le joueur voit « Dégâts infligés : N ».
- **Économie du tour sur une ligne** (`TurnEconomy` en `compact`) : les pastilles du module de règles, les mètres restants et
  « Fin du tour » discret. Le nom du déplacement donné par le module est celui du compteur (`role="meter"`) et de l'infobulle.
- **Hors de son tour** : « Au tour de X », « toi : dans N tours », mes PV, mes états, et ma réaction encore disponible (texte et pastille).
- **Plus de** liste « Action » et cases « Cible », de bloc « Jet d'attaque » (le jet libre à bonus saisi est dans ☰ Ma fiche, « Jet libre »),
  de « Jets en un clic » ni de « Décrire mon action au MJ » : le champ du bas (« Autre chose ? (se cacher, aider…) ») sert à cela.
- Une exception de portée accordée pendant que le joueur attend lance le jet tout de suite (MD-13) ; accordée avant un rechargement,
  elle libère seulement le bouton.

## ☰ Ma fiche et mes jets (lot 2, `SheetRolls` dans `components/OneClick.tsx`)

- **Une ligne = un jet** : six caractéristiques en tuiles, puis les compétences (maîtrisées en tête, les autres sous « Toutes les
  compétences (N) »), puis « Sauvegardes ». Un toucher lance ; aux vrais dés, la ligne ouvre « Tape ton résultat ». Le jet rejoint
  le récit (journal des résolutions). *Maîtrisée* = le bonus de la compétence dépasse le test brut de sa caractéristique (la fiche
  ne donne pas la maîtrise dans `roll-options` : pas de changement de contrat) ; sans test de caractéristique pour comparer,
  toutes les compétences restent en tête.
- **Sélecteur Normal / Avantage / Désavantage** au-dessus : il s'impose au jet suivant (ou à la proposition des règles) puis revient à
  Normal. Un mode proposé par les règles avec sa raison (`notices`) reste affiché et corrigeable avant de lancer.
- **Section repliée en bas** : états (et « Poser un état »), concentration, emplacements de sorts, ressources, dés de vie, initiative.
- **Jet secret** inchangé : décidé par le MJ dans sa demande ; le joueur voit « Jet secret envoyé au MJ », jamais le résultat.

Tests : `tests/test_ecran_joueur_lot2_browser.py` (390 × 844), `tests/test_ecran_joueur_browser.py` (390 × 844 et 1280 × 800), `tests/test_top_bar_widths_browser.py` (balayage 320–1100 px),
`tests/test_voice_chat_browser.py` (pastille ◉).
