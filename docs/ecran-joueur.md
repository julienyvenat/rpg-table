# Écran du joueur simplifié (YVE-547, lot 1)

Maquette validée par Julien le 01/01/2027 (écrans 2, 3 et 5 gauche). Frontend : `frontend/src/pages/PlayerView.tsx`.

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

Tests : `tests/test_ecran_joueur_browser.py` (390 × 844 et 1280 × 800), `tests/test_top_bar_widths_browser.py` (balayage 320–1100 px),
`tests/test_voice_chat_browser.py` (pastille ◉).
