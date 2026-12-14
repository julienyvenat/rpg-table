# Table « jeu vidéo » : mise en scène du récit et des combats

Couche de présentation du front de jeu (`frontend/src`). Elle ne crée, ne calcule et
n'écrit aucun état de jeu : la table reste l'autorité des dés, tours, déplacements et
du brouillard. Tout se lit dans le snapshot et les événements déjà projetés par rôle.

## Ce qui est livré

1. **Frise d'initiative** (`InitiativeBar.tsx`) : round, combattant actif mis en avant,
   « À vous de jouer ! » pour son propre personnage, jauge de déplacement
   `moved_ft / walk_speed_ft` du combattant actif. Les combattants cachés au joueur
   sont déjà retirés par la projection serveur ; le MJ les voit marqués « caché ».
2. **Pions vivants** (`static/battlemap.js`) : les nœuds sont conservés entre deux
   états, le déplacement confirmé est donc animé ; pion actif pulsant ; aperçu pendant
   le glisser (sans modifier l'état avant confirmation) ; PNJ/créatures distingués ;
   bulles « Touché ! / Soin / Nouvel état / État levé / Sort lancé » sur
   `agent.effect.applied`. **Pas de barre de PV** : la table ne détient pas les PV
   (service characters) et les joueurs ne reçoivent que le type et la cible de l'effet.
3. **Bandeaux de combat** (`CombatBanner.tsx`) : « Combat ! », « Round N »,
   « À vous de jouer ! », « Fin du combat ». Jamais au premier chargement, jamais
   bloquants (aucun clic intercepté).
4. **Récit façon roman visuel** (`StoryStage.tsx`) : dernière image de scène publiée
   en fond, boîte de dialogue écrite lettre à lettre (un clic affiche tout),
   navigation dans les passages, carte « Nouvelle scène » à chaque image de scène
   publiée en direct. Le texte complet est fourni d'emblée aux lecteurs d'écran.
5. **Dés animés** (`DiceTray.tsx`) : suspense de 0,9 s puis total du serveur,
   effets « Réussite critique ! » / « Échec critique ! » d'après `crit` du reçu.
6. **Brouillard de guerre** : voir [battlemap.md](battlemap.md#brouillard-de-guerre).

7. **Effets visuels de combat** (CDC Effets visuels, lot 2) : projectiles, explosions, impacts, soins, états,
   coups critiques et morts joués automatiquement sur la carte après chaque résolution du moteur de règles, avec
   tremblements et ralenti désactivables. Voir [visual-effects.md](visual-effects.md).

Seuls les événements arrivés **en direct** déclenchent animations et sons
(`useFreshEvents`) : l'historique rejoué à la connexion ne relance rien.

## Réglages et accessibilité

Menu « Effets » de la barre du haut : animations (actives par défaut) et bruitages
(désactivés par défaut). Les bruitages sont synthétisés en WebAudio : aucun fichier
audio, donc aucune licence ni téléchargement : lancer de dés, résultat critique des dés, début et fin de combat,
tour, nouvelle scène. Quand le son d'ambiance de l'écran est actif (joueur à distance), ils passent par le bus
« bruitages » du mixeur, dont le curseur les règle, et le coup porté ou le soin est laissé au bruitage de la
bibliothèque joué pour chaque coup ([ambiance.md](ambiance.md), « Bruitages des coups ») : jamais deux sons pour un
coup. Le choix est mémorisé dans
`localStorage` seulement après une action explicite. `prefers-reduced-motion`
désactive toutes les animations, quel que soit le réglage.

## Hors périmètre

- Musique d'ambiance automatique par humeur de scène : spec ambiance séparée, elle
  dépend du choix des pistes et de leurs licences (décision humaine).
- Titres de chapitres : la table ne connaît pas les scènes du scénario (codex) ;
  la carte affiche « Nouvelle scène » sans titre inventé.

## Tests

- `tests/test_fog.py` : modèle, projection, commande MJ REST/WS, rejeu, redimensionnement.
- `tests/test_battlemap_fx_browser.py` : pion actif, nœuds conservés, bulles, tracé du brouillard.
- `tests/test_game_feel_browser.py` : frise, bandeaux, dés, roman visuel, mouvement réduit
  (banc `frontend/test/fx-harness.tsx`, non livré).
- `tests/test_play_browser_real.py` : récit mis en scène et dés en parcours réel.
