# Bulles d'aide de la première séance (P9, lot 5)

CDC « Parcours jusqu'à la première séance et démo de recette », PRS-8 et PRS-9. Couche de présentation de l'écran
joueur (`frontend/src/components/HelpTips.tsx`) : aucun état de jeu, aucun appel serveur.

- **Une bulle à la fois, au moment utile.** Chaque bulle est liée à un bouton et n'apparaît que lorsque ce bouton
  sert : message privé non lu (bandeau violet), son tour de combat (« Attaquer », « Fin du tour »), onglet Récit,
  jet depuis la fiche (« Lancer »), actions rapides (« Agir »), « Voir la carte » en exploration. Si plusieurs servent
  en même temps, l'ordre ci-dessus décide.
- **Elles ne reviennent pas.** « Compris » range la bulle pour de bon. « Couper l'aide » les coupe toutes ; la case
  « Bulles d'aide » du menu « Effets » les rallume (seules les bulles pas encore vues reviennent).
- **« Comment jouer »** : lien du menu « Effets » vers la page du hub (`/comment-jouer`, `/how-to-play` en anglais).
- **Stockage** : `localStorage`, clé `rpg-table.help:<sujet>`, `{on, seen}`. Les bulles suivent donc le joueur sur
  cet appareil ; sur un autre appareil, celles qu'il n'y a pas encore vues réapparaissent une fois.
- **Langues** : textes FR et EN, choisis par la langue de la table (`table.lang`).
- Écran joueur uniquement : la vue MJ et la télé n'ont pas de bulles.

Tests : `tests/test_help_tips_browser.py` (écran joueur scripté à 390 px).
