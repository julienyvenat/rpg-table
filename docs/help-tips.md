# Tutoriel de la première arrivée (P9, lot 5, puis YVE-552)

CDC « Parcours jusqu'à la première séance et démo de recette », PRS-8 et PRS-9, repris par YVE-547 (écrans simplifiés, lot 1).
Couche de présentation de l'écran joueur (`frontend/src/components/HelpTips.tsx`) : aucun état de jeu, aucun appel serveur.

- **Trois cartes, une seule fois par joueur** : « Raconter », « Les dés », « Le menu ☰ » (« Passer » / « Suivant »), à la
  première arrivée sur la table. Les anciennes bulles d'aide éparses ont disparu.
- **Une seule fois** : « Passer » comme la fin de la 3ᵉ carte rangent le tutoriel pour de bon, même après un rechargement.
  Un joueur qui avait coupé les bulles (`on: false`) ne le voit pas non plus.
- **Le revoir** : ☰ « Comment jouer » rouvre les trois cartes sans changer ce qui est gardé. Le guide complet du hub
  (`/comment-jouer`, `/how-to-play` en anglais) est lié dans ☰ « Réglages ».
- **Stockage** : `localStorage`, clé `rpg-table.help:<sujet>`, `{tutorial}` (et l'ancien `{on, seen}`, ignoré). Le tutoriel suit
  donc le joueur sur cet appareil ; sur un autre appareil, il réapparaît une fois.
- **Langues** : textes FR et EN, choisis par la langue de la table (`table.lang`).
- Écran joueur uniquement : la vue MJ et la télé n'ont pas de tutoriel.

Tests : `tests/test_ecran_joueur_browser.py` (tutoriel, 390 × 844) et `tests/test_help_tips_browser.py`.
