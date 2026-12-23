# Dessin et pointeur partagé — lots 0, 1, 2 et 3

Source : CDC « Dessin et pointeur partagé » v1.0, validé le 07/12/2026 (lot 0 : DP-1 à DP-6 ; lot 1, contrôle du MJ :
DP-7, DP-9 ; lot 2, zones cachées : DP-8 ; lot 3, MJ IA : DP-11). Code : `rpg_table/drawings.py` (table), `rpg_table/static/drawing.js` (couche de la
carte), `frontend/src/components/Drawing.tsx` (outil « Dessiner »).

## Parcours

1. **« ✏️ Dessiner »** : sur « Voir la carte » (téléphone d'un joueur, 390 px) et sous la carte du MJ. L'outil marche sur
   une carte en lecture seule : un dessin ne change rien à la partie. La télé montre, elle ne dessine pas.
2. **Pointer** (DP-1) : outil « 👆 Pointer », on touche la carte ; un signal animé (deux anneaux et un point, 2,4 s)
   apparaît à cet endroit chez tout le monde, télé comprise, dans la couleur de son auteur. Sans outil choisi, un
   **appui long** (600 ms) sur une case vide pointe aussi.
3. **Dessiner** (DP-2) : « 〰️ Main levée », « ➖ Ligne », « ➡️ Flèche », « ⭕ Cercle » (centre puis bord). Le trait suit
   le doigt sur l'écran de son auteur, et part en direct vers les autres écrans (environ 20 images par seconde).
4. **Une couleur par participant** (DP-3), donnée par la table à son arrivée dans la partie et gardée toute la séance ;
   la barre de l'outil la montre (« Votre couleur »).
5. **Éphémère par défaut** (DP-4) : un dessin fini s'efface seul de chaque écran au bout de 8 s (il pâlit sur les 2
   dernières). **« 📌 Épingler le dernier dessin »** garde le dernier dessin encore à l'écran, quel qu'en soit l'auteur
   (le groupe valide le plan) ; l'auteur reste celui qui l'a tracé. Un dessin épinglé reste jusqu'à la fin de la séance
   et revient à la reconnexion ; son auteur (ou le MJ) le retire.
6. **Contrôle du MJ** (lot 1) : la case « Dessin privé (vous seul) » garde ses traits pour lui (en pointillés sur son
   écran, DP-7) ; **« 👁️ Montrer au groupe »** donne à tous son dernier dessin privé encore à l'écran (éphémère, il reste
   8 s de plus ; épinglé, il reste épinglé). **« 🧽 Tout effacer »** retire tous les dessins de la séance de chaque écran,
   privés et épinglés compris (DP-9). La case **« Les joueurs peuvent dessiner et pointer (séance) »** coupe ou rouvre le
   dessin des joueurs : coupé, leur bouton « ✏️ Dessiner » est grisé avec « Le MJ a coupé le dessin pour les joueurs. »
   et l'appui long ne pointe plus ; le MJ dessine toujours.
7. **Les jetons ne bougent pas** (DP-5) : avec un outil choisi, le doigt pointe ou dessine et ne déplace aucun jeton ;
   sans outil, glisser déplace le jeton comme avant et ne dessine rien.

## Contrat WebSocket

Positions en cases, fractions comprises (`{x, y}`, coin haut gauche de la carte en `(0, 0)`, au plus la largeur et la
hauteur de la carte).

| Commande | Charge | Réponse |
|---|---|---|
| `pointer.show` | `{x, y}` | aucun ack ; `pointer.shown` à la salle |
| `drawing.stroke` | `{drawing_id, shape, points, visibility?}` (tracé en cours : 1 à 200 points) | aucun ack ; `drawing.stroke` à la salle |
| `drawing.create` | `{drawing_id, shape, points, pinned?, visibility?}` | ack `{dessin}` ; `drawing.created` (éphémère) ou `drawing.pinned` |
| `drawing.pin` | `{drawing_id}` | ack `{dessin}` ; `drawing.pinned` |
| `drawing.delete` | `{drawing_id}` | ack `{drawing_id}` ; `drawing.deleted` |
| `drawing.show` | `{drawing_id}` (MJ, un de ses dessins privés) | ack `{dessin}` partagé ; `drawing.created` (éphémère, 8 s de plus) ou `drawing.pinned` à tous |
| `drawing.clear` | `{}` (MJ) | ack `{}` ; `drawings.cleared` à tous |

- `shape` : `freehand` (2 à 200 points), `line` et `arrow` (départ, arrivée), `circle` (centre, un point du bord).
- `visibility` : `shared` (défaut, tout le groupe et la télé, DP-6) ou `private` (le MJ seul, DP-7 : l'événement ne
  va qu'aux écrans de son auteur, jamais à un autre MJ ni à la télé ; `GET /drawings` et l'instantané ne le rendent
  qu'à lui). Un joueur qui envoie `private` reçoit `forbidden`.
- **Dessin** (ack, événements, instantané, REST) : `drawing_id`, `session_id`, `author_sub`, `color`, `shape`,
  `points`, `pinned`, `visibility`, `created_at` ; un dessin éphémère porte aussi `expires_in_ms` (8000).
- `pointer.shown` : `{author_sub, color, x, y}`. `drawing.stroke` (relayé) : `{drawing_id, author_sub, color, shape,
  points, visibility}`. `drawing.deleted` : `{drawing_id}`. `drawings.cleared` : `{}` (tout part des écrans).
- `pointer.shown`, `drawing.*` et `drawings.cleared` n'ont ni `seq` ni `event_id` : ils ne sont jamais rejoués ni
  inscrits au journal.
- `session.ready.drawing_color` : la couleur du participant (absente pour la télé).
- `state.snapshot.drawings` : les dessins épinglés que voit cet écran, dans l'ordre où ils ont été épinglés. Relu à
  chaque (re)connexion.
- REST : `GET /api/v1/sessions/{id}/drawings` → `{items: [dessin…]}`, les mêmes ; `?view=tv` (ou une télé appairée) :
  les dessins partagés seulement.

## Contrôle et réglage de séance

- `state.player_drawing` (défaut `true`, comme `state.range_requests`) : faux, les joueurs ne pointent ni ne
  dessinent (`403 drawing_disabled`) ; le MJ si. Le MJ le change avec `PATCH /api/v1/sessions/{id}/player-drawing`
  `{operation_id, expected_version, enabled}` (commande d'affichage versionnée, comme `/range-requests`), ou
  `state.replace`.
- `drawing.show` et `drawing.clear` : le MJ seul (`403 forbidden` pour un joueur ou la télé). `drawing.show` d'un dessin
  qui n'est pas un dessin privé de ce MJ encore à l'écran (déjà partagé, d'un autre, effacé) : `409 drawing_not_found`.
- `drawing.pin` d'un dessin déjà effacé des écrans (plus de 8 s) ou inconnu : `409 drawing_not_found` (la connexion
  reste ouverte). Un `drawing_id` déjà pris : `409 conflict`.
- Partie en pause ou terminée : `409 session_paused` / `session_ended` pour toutes les commandes de dessin, le
  pointage et le tracé en cours compris.
- Un `drawing_id` reste à celui qui l'a commencé (premier tracé ou création) : un autre qui l'envoie reçoit
  `403 forbidden` (comme un gabarit de zone). Épingler reste ouvert à tous.

## Zones cachées (lot 2, DP-8)

Le refus est **côté serveur** (`Drawings.assert_seen`) ; l'écran n'est qu'un confort. Pour un joueur, `pointer.show`,
`drawing.stroke` et `drawing.create` sont refusés en entier (`403 hidden_area`, connexion ouverte) dès qu'**un seul**
point tombe sur une case cachée :

- dans le brouillard du MJ (zone peinte cachée, ou hors des zones révélées d'un brouillard actif : `cell_fogged`) ;
- sur une carte à murs, hors de ce que voient ou se rappellent les personnages de l'auteur (`vision_view`, comme la
  projection des jetons) ; une case se lit par `floor(x), floor(y)`.

Le refus ne dépend pas de ce que la case contient : même code, même message pour une case vide et pour une case où se
tient une créature cachée. Rien n'est envoyé aux autres écrans, et l'identifiant d'un dessin refusé n'est pas pris. Le
MJ n'est pas limité. Seuls les points sont contrôlés, pas le segment qui les relie.

## Bornes

- Débit : le pointage et le tracé en cours ont le seau des gabarits de zone (30 par seconde, rafale de 40) ; les autres
  commandes celui de la table (10 par seconde, rafale de 20).
- Points : 200 au plus par dessin ; positions entre 0 et la taille de la carte.
- 100 dessins épinglés au plus par séance (`409 drawings_full`) ; 100 dessins éphémères encore à l'écran au plus
  (`429`).
- Délai : le pointage et le tracé prennent le chemin de `zone.preview` (contrôle d'appartenance réutilisé 2 s, seule la
  dernière image d'un tracé attend dans la file d'un écran) : moins de 150 ms jusqu'aux autres écrans.

## MJ IA (lot 3)

- **Pointer** (DP-10) : `POST /api/v1/sessions/{id}/pointer` `{x, y}` (en cases) ou `{wall_id}` (le milieu de ce mur
  ou de cette porte, calculé par la table) → `{author_sub, color, x, y}`, et le même `pointer.shown` que
  `pointer.show` à toute la salle, télé comprise. MJ courant (le MJ IA, identité de service de gm-agents, ou le MJ
  humain), `table:state` ; refusé à un MJ IA suspendu (`409 ai_gm_suspended`), partie en pause ou finie comprise. Une
  porte secrète pas encore trouvée n'existe pas (`404`) : la pointer la dévoilerait. Seau des images en direct. Rien
  n'est gardé ni journalisé. Outil MCP `point_on_map`.
- **Lire le plan des joueurs** (DP-11) : `GET /api/v1/sessions/{id}/drawings/plan` → `{items}`, les dessins épinglés
  **partagés** dans l'ordre où ils ont été épinglés, jamais un éphémère ni un dessin privé (même à son auteur). Chaque
  dessin porte en plus `cells` (cases de ses points, `[x, y]` entiers, doublons voisins retirés : départ et arrivée
  d'une flèche, centre et bord d'un cercle), `radius` (cercle, en cases) et `author` : `{sub, role (player, gm, ou
  null s'il n'est plus membre de la campagne, lu au hub), character_ref (joueur), name (nom du pion de son personnage, null sans pion)}`. MJ
  courant, `table:read`, partie en cours ou non. Outil MCP `get_pinned_drawings`.

## Fin de séance et changement de carte

Hors v1, rien ne passe d'une séance à l'autre : la fin de la partie efface les dessins épinglés et les couleurs, et
`drawings.cleared` les retire des écrans. Une autre carte (taille, image ou grille) efface les dessins épinglés sur
l'ancienne.
