# Mesure des distances à la table — lot 1

Source : CDC « Mesure des distances » v1.0, validé le 07/12/2026 (MD-1, MD-2, MD-8, MD-9, MD-11). Le calcul est celui
de rpg-rules (`measure_path`, paquet 1.8.0, `docs/resolution-contract.md` dans rpg-rules). La table ne connaît ni la
méthode des diagonales ni le pas de la grille du système : tout vient du moteur, et d'une règle maison de l'univers.

## Parcours

1. **« 📏 Mesurer »** : sur « Voir la carte » (téléphone d'un joueur, 390 px) et sous la carte du MJ. L'outil marche
   aussi sur une carte en lecture seule : une mesure ne change rien à la partie.
2. **Règle à glisser** (MD-1) : le doigt part d'une case et glisse jusqu'à une autre ; la règle va de centre de case à
   centre de case et affiche sa longueur à plat (« 9 m (6 cases) ») sous le doigt, sans rien envoyer à la table
   (moins de 150 ms).
3. **Points de passage** (MD-2) : chaque nouvel appui ajoute un point ; glisser déplace ce dernier point. 50 points au
   plus. « Effacer » repart d'une règle vide.
4. **À l'arrêt du doigt** (doigt levé, ou immobile 350 ms) : un seul `POST /measures`, donc un seul appel à rpg-rules.
   La barre de l'outil affiche la distance du moteur, en mètres et en cases.
5. **Privée par défaut** (MD-8) : « Visible par vous seul ». Rien ne part vers les autres écrans.
6. **« Partager sur la télé »** (MD-9, MD-11) : la mesure s'affiche, en jaune, sur la télé et sur les cartes des
   joueurs et du MJ ; « Ne plus partager », « Effacer » ou « Fermer la règle » l'en retirent. Le MJ mesure et partage
   comme un joueur, et peut retirer de la télé une mesure partagée par un joueur.
7. **Moteur indisponible** : la table calcule la distance à plat (une case par pas, diagonales comprises, comme le
   SRD) et l'affiche « ≈ 9 m (6 cases) » avec « Distance approximative : le moteur de règles ne répond pas. » Jamais
   de blocage.

## Règle maison (diagonales)

La méthode des diagonales vient du paquet du système (`distances.diagonal_method`, `equal` pour D&D 5.2.1). Un univers
la change par une règle maison validée dans rpg-codex : cible `parameter/distances-diagonal-method`, mode `replace`,
recette `{"value": "alternate"}` (ou `euclidean`). La table relit les règles maison de l'univers (cache 30 s, partagé
avec les zones d'effet) et n'envoie à rpg-rules que celles qui règlent les distances. Codex injoignable : méthode du
système, note `house_rules_unavailable`.

## Ce qui ne révèle rien

- Le moteur ne reçoit que les points de la règle et la grille de la carte, **aucune créature** : un jeton caché ne
  pèse pas sur la réponse et n'y apparaît pas.
- Une mesure privée n'est diffusée à personne, pas même au MJ ; `GET /measures` ne la rend qu'à son auteur.
- Les mesures restent en mémoire de la table (5 par auteur au plus) : jamais dans le journal, jamais rejouées, perdues
  au redémarrage. La fin de la partie les efface toutes (`measure.cleared` pour les partagées) et une autre carte
  efface celles de l'ancienne : rien n'est conservé après la partie. On ne mesure que pendant la partie (409 en pause
  ou terminée).
- On ne mesure que ce qu'on voit (MD-10, lot 3, ci-dessous).

## API

| Route | Rôle |
|---|---|
| `POST /api/v1/sessions/{id}/measures` | `{measure_id, points: [{x, y}…], shared?, lang?}` (cases entières, 2 à 50 points, sur la carte, 2 000 cases au plus comme `max_path_cells` du moteur) → `{measure_id, actor_sub, points, shared, distance: {cells, feet, meters}, approximate, diagonal_method, notes}` |
| `GET /api/v1/sessions/{id}/measures?view=` | Les mesures partagées et les siennes ; `view=tv` (ou la télé) : les partagées seulement |
| `DELETE /api/v1/sessions/{id}/measures/{measure_id}` | L'auteur ; le MJ pour une mesure partagée (204) |

Une mesure appartient à son auteur : un autre ne la change pas (403 si elle est partagée, 404 si elle est privée). Les
mêmes points renvoyés avec `shared` changé ne rappellent pas le moteur. La télé ne mesure pas (403).

## WebSocket

Événements éphémères, sans `seq` ni rejeu, identiques pour tous les écrans : `measure.shared` (la mesure, telle que
`POST /measures` la renvoie) et `measure.cleared` (`{measure_id}`). Les écrans relisent `GET /measures` à chaque
(re)connexion.

## Vérification

- `tests/test_measures.py` : mètres et cases, segments, mesure privée vue de son seul auteur et partagée vue par la
  télé, les joueurs et le MJ (test par rôle), propriété, repli à plat, règle maison.
- `tests/test_measures_real.py` : vrai rpg-rules 1.8.0 et vrai rpg-codex, « 9 m (6 cases) » du jeton à la porte, règle
  maison `alternate`.
- `tests/test_measures_browser.py` : téléphone de 390 px (règle sous le doigt en moins de 150 ms, un appel à l'arrêt,
  point de passage, partage, distance approximative) et télé.

## Lot 2 : déplacement restant, portée et « Demander au MJ »

Exigences MD-4, MD-6, MD-7, MD-12 à MD-14 (module `rpg_table/ranges.py`, composant `frontend/src/components/Ranges.tsx`).

**Déplacement restant (MD-4, MD-6).** Le joueur glisse son propre jeton sur l'écran « Carte ». Au-dessus de la case
visée, la carte affiche la distance parcourue et, pour le combattant actif, le déplacement restant
(« 3 m / reste 3 m ») : `walk_speed_ft − moved_ft`, converti à 1,5 m pour 5 pieds comme le moteur. Le compte est d'une
case par pas ; sur une carte avec murs ou terrain difficile, il reprend le coût du trajet que la table propose
(`movement_cells`). Au-delà du restant, l'étiquette passe au rouge (« au-delà du déplacement ») et le déplacement n'est
pas envoyé ; la table le refuse de toute façon (409 `movement_exceeded`). Le MJ peut toujours placer le jeton plus loin
(placement libre, `override_speed`). Le budget serveur convertit désormais les mètres à 0,3 m/ft (au lieu de 0,3048) :
le « reste 3 m » affiché est exact.

**Portée quand on vise (MD-7).** Dans « Attaques et sorts », le joueur choisit une arme équipée ou un sort de sa fiche.
La table demande à rpg-rules `check_range` pour chaque créature **que ce joueur voit** (projection par rôle et vision) :
une créature cachée n'est ni envoyée au moteur ni listée. Chaque cible porte sa distance et sa bande : à portée, portée
longue (désavantage) ou hors de portée, grisée mais **sélectionnable** (MD-12). Un jet d'attaque envoyé avec sa source
(`range` dans `POST /resolve`) est vérifié au serveur : portée longue, la table ajoute la source de désavantage
« portée longue » ; hors de portée, le jet d'un joueur est refusé (409 `out_of_range`) et rien ne part vers le moteur,
sauf exception accordée. Le MJ n'est jamais bloqué. Moteur indisponible : distance à plat signalée approximative, rien
n'est grisé, rien n'est refusé.

**« Demander au MJ » (MD-12 à MD-14).** Sur une cible hors de portée, le bouton remplace « Lancer ». La demande va au MJ
et à son auteur seulement (`range_request.updated`), jamais aux autres joueurs ni à la télé.
- MJ humain (MD-13) : le panneau « Demandes d'exception de portée » (mode combat) accepte ou refuse d'un clic, avec une
  raison facultative. Accordée, l'exception est notée au journal de la partie (entrée publique `message`, `data.kind: "range_exception"` :
  qui vise quoi, à quelle distance, avec quoi, et la portée) et le jet du joueur part aussitôt, comme s'il avait appuyé
  sur « Lancer ». Elle sert une fois, pour ce personnage, cette cible et cette arme ou ce sort ; le tour envoyé au MJ IA (qui nomme la
  cible) reste visible du MJ seul.
- MJ IA (MD-14) : la table lui envoie un tour `range_request` (la demande en clair et son identifiant). Il lit la fiche,
  accepte si une capacité ou la situation le justifie, sinon refuse en expliquant pourquoi, par l'outil MCP
  `decide_range_request`. Tant qu'il n'a pas tranché, l'hôte ne décide pas à sa place (409 `ai_gm_decides`), sauf s'il
  a repris la main. Avec Claude MJ, la demande attend dans `list_range_requests`.
- Le MJ peut couper les demandes pour la séance (`PATCH /range-requests {enabled}`, état `range_requests`) : la cible
  reste grisée et l'écran du joueur le dit.

| Route | Rôle |
|---|---|
| `POST /api/v1/sessions/{id}/ranges` | `{user, source: {item}|{spell}, lang?}` → `{user, source, approximate, notes, targets: [{target, band, disadvantage, distance_feet, distance_meters, normal_feet, normal_meters, long_feet, long_meters}]}` ; un joueur vise avec son personnage seulement (403) |
| `POST /api/v1/sessions/{id}/range-requests` | `{operation_id, user, target, source, label?, lang?}` → la demande (`pending`) ; 404 pour une cible que le joueur ne voit pas, 409 `range_requests_disabled` |
| `GET /api/v1/sessions/{id}/range-requests?status=` | Toutes pour le MJ, les siennes pour un joueur |
| `POST /api/v1/sessions/{id}/range-requests/{uuid}/decision` | MJ : `{operation_id, accepted, reason?}` ; une seule décision (409 ensuite) |
| `PATCH /api/v1/sessions/{id}/range-requests` | MJ : `{operation_id, expected_version, enabled}` |

Outils MCP équivalents : `list_range_requests`, `decide_range_request` (le MJ IA, `table:write`).

Limites connues du lot 2 :
- La vérification de portée au serveur suit la source que l'écran envoie (`range`) : un jet d'attaque sans `range`
  (appel direct de l'API) n'est ni refusé ni mis en désavantage. `attack_roll` ne porte pas l'arme, et la table fait déjà
  confiance au client pour le modificateur.
- Une exception accordée n'expire pas : elle reste utilisable une fois, pour ce personnage, cette cible et cette arme ou
  ce sort. Le jet part tout seul seulement si l'acceptation arrive pendant que le joueur attend ; après un
  rechargement, « Lancer » revient et le joueur décide.
- Avec Claude MJ, la demande attend dans `list_range_requests`.

Statuts d'une demande : `pending`, `accepted`, `refused`, `used` (l'exception a servi à un jet résolu).

Vérification du lot 2 : `tests/test_ranges.py` (bandes par rôle, créature cachée jamais envoyée, repli approximatif,
désavantage, refus sans appel au moteur, demande acceptée → jet parti et journal, refusée → rien ne part, coupure pour la
séance, tour du MJ IA et décision par MCP), `tests/test_ranges_browser.py` (390 px : « 3 m / reste 3 m », refus
au-delà, cible grisée, demande, acceptation qui lance le jet, boutons du MJ), `tests/test_combat.py` (conversion
0,3 m/ft). Côté rpg-gm-agents : `tests/test_range_requests.py`.

## Lot 3 : trajet qui contourne les murs, mesure limitée à ce qu'on voit

Exigences MD-5, MD-10 et MD-16 côté trajet.

**On ne mesure que ce qu'on voit (MD-10).** Un joueur ne pose la règle (départ et points de passage) que sur les cases
que connaissent ses personnages : vues ou explorées sur une carte avec murs (`vision.cells` différent de `0`), hors du
brouillard du MJ partout (zones révélées, zones toujours cachées). C'est la même source que sa projection de l'état
(`state.known_cells`) : la table ne lui interdit que ce qu'il sait déjà ne pas connaître. Une créature qu'il perçoit
(silhouette repérée dans le noir) est déjà sur son écran : on mesure jusqu'à elle.
- Sur la carte, la règle s'arrête sur la dernière case connue ; un appui dans l'inexploré ne pose rien. La barre d'état
  de la carte le dit : « On ne mesure que ce que vos personnages connaissent. »
- La table vérifie de nouveau : `POST /measures` avec un point sur une case inconnue répond `422`
  `measure_out_of_sight`, avant tout appel au moteur. Le refus est le même devant un ennemi caché, une porte secrète ou
  une case vide : il ne dit rien de ce qu'il y a là. Si l'écran est en retard (le MJ vient de cacher une zone), la
  barre de l'outil donne la même raison.
- Sur une case connue, une mesure ne trahit rien non plus : le moteur ne reçoit que les points, ni créature, ni mur,
  ni porte (lot 1).
- Le MJ (humain ou IA) mesure toute la carte (MD-11).

**Trajet qui contourne les murs (MD-5, MD-16).** Le trajet proposé pendant qu'on glisse un jeton est celui du lot 6
des murs (`GET /tokens/{uuid}/path`, [vision](vision.md), « Déplacements ») : le plus court chemin (A*) autour des murs,
fenêtres et portes fermées, qui compte le terrain difficile (lot 4) ; le déplacement restant du lot 2 en reprend le
coût. Pour un joueur, il ne passe que par les cases que connaissent ses personnages ; depuis le lot 3, une zone que le
brouillard du MJ cache de nouveau en est retirée aussi, comme de sa projection : ni le tracé, ni son coût, ni un refus ne
disent ce qu'elle contient. Seule la case d'arrivée peut être inconnue (un pas dans le noir). Conséquence voulue : sur
une carte avec murs, si le MJ cache toute la carte (brouillard activé sans zone révélée, « Tout cacher »), un joueur
n'avance plus que pas à pas, comme dans l'inexploré.

Vérification du lot 3 : `tests/test_measures_vision.py` (tests par rôle : règle refusée sur l'inexploré pour le joueur,
acceptée pour le MJ ; une silhouette repérée se mesure ; même refus devant l'orc caché, derrière la porte secrète et sur une case vide ; brouillard du MJ
sans murs ; trajet du joueur par la porte ouverte, aussi long que celui du MJ ; trajet qui évite une zone cachée de
nouveau), `tests/test_measures_browser.py` (390 px : la règle s'arrête au bord de l'inexploré et le dit, atteint une
silhouette, et un refus de la table donne sa raison). Démo de
recette : étape `vision-mesure` du passage « vision » (rpg-platform).
