# Battlemap — tâche 05

Les mutations passent par la même autorité de salle que les dés. REST, WS et
MCP utilisent le même verrou, contrôle hub courant, version et reçu persistant.
Carte et jetons survivent au redémarrage ; un retry garde son event_id et sa
version sans seconde diffusion. Un operation_id changé ou réutilisé entre
routes produit409. La grille borne aussi l'empreinte des grands jetons.

Routes sous `/api/v1/sessions/{uuid}` :

| Route | Corps en plus de operation_id UUID et expected_version entier |
|---|---|
| PATCH `/map` | map : asset_ref nullable, width/height1..200, cell_size16..256, distance_per_cell>0, unit ft/m, kind world/region/place facultatif, path (fil d'Ariane, 3 noms de 80 caractères au plus) |
| POST `/tokens` | source_ref, name{en,fr}, x,y, size1..4, visibility public/gm, asset_ref nullable |
| PATCH `/tokens/{uuid}` | name, size, visibility ou asset_ref ; seuls les champs fournis sont modifiés |
| DELETE `/tokens/{uuid}` | aucun |
| POST `/tokens/{uuid}/move` | x,y entiers |

Carte : objet complet, avec valeurs par défaut du schéma pour les champs omis.
Création de jeton : identifiant généré par le serveur et conservé dans snapshot ;
aucun propriétaire fourni par le client. La source d'un identifiant ne change
jamais. Le serveur refuse un jeton characters absent du roster courant.
Les sources PJ sont vérifiées chez characters (campagne, univers, édition,
propriétaire) et les PNJ chez codex (univers et campagne avec grant table).
Le type canonique est codex:npc ; codex:monster n'est pas une ressource codex.
Les références gardent leur service ; aucune fiche/lore privée n'est copiée.

Carte et gestion des jetons exigent table:write et MJ courant. Le mouvement
joueur exige table:state, un PJ public actuellement assigné au sujet et sa
véritable fiche. Le MJ peut placer tous les jetons. Les règles de mouvement
en combat sont livrées au06 ; jusque-là un déplacement joueur en combat est
refusé. PUT /state applique aussi la validation des sources, pour empêcher
un contournement par remplacement complet.

Médias : références media:asset/UUID, origine fixe TABLE_MEDIA_ORIGIN, audience
rpg-media et scopes dédiés. Une carte publique exige un asset battlemap révélé,
PNG/JPEG, de la même campagne et du même univers. Les portraits d'un jeton
public doivent être révélés. Une URL client n'est jamais acceptée. GET
`/assets/{uuid}/file` vérifie l'appartenance, l'usage dans le snapshot visible,
les métadonnées actuelles chez media puis le fichier borné8MiB ; no-store et
nosniff. Aucune URL distante ni JWT n'est renvoyé au navigateur. Dépendance de
publication : ticket10 de rpg-media, mutation MJ explicite de visibilité.

WS : map.update, token.create, token.update, token.delete et token.move ; même
payload que REST, token_id UUID ajouté aux trois dernières commandes. Après
commit : state.updated projeté selon le destinataire puis ack du demandeur.
Reprise et historique utilisent la projection existante. MCP move_token reçoit
session_id, token_id (UUID), operation_id, expected_version, x,y ; HTTP et stdio
passent tous deux par le serveur autoritaire.

Le composant `/static/battlemap.js` définit `<rpg-battlemap>`. Son parent fournit
sessionId, role, subject, lang et snapshot. L'événement token-move contient une
intention versionnée à envoyer au serveur ; le composant attend la confirmation
et le nouveau snapshot pour changer la position. confirm(message) fournit le
statut utilisateur. Zoom, pan et fit restent locaux. Déplacement à la souris,
au pointeur tactile et avec flèches au clavier ; boutons accessibles, labels
texte échappés et largeur390px. Le branchement dans le front de jeu authentifié
et le SSO restent au10 ; aucun JWT navigateur provisoire n'est ajouté.

Vérifications : tests/test_battlemap.py (transactions/politiques),
tests/test_sources_contracts.py (façades bornées et audience),
tests/test_battlemap_browser.py (Chromium390px, zoom/pan, clavier/drag et absence
HTML injecté), tests/test_battlemap_real.py (vrais hub, rules, characters, codex,
media). Installer .[dev,integration] et `playwright install chromium` pour les
preuves navigateur ; dépôts frères et leurs environnements sont nécessaires
pour la pile réelle. Le fournisseur d'image de test seul est synthétique.

Depuis06 : les commandes combat contrôlent phase, initiative et budgets
([contrat](combat.md)). Les preuves cinq services utilisent aussi le vrai
rattachement characters14 et l'assignation hub corrigée13 ; aucun seed de campagne
PJ n'est nécessaire. Les jetons existants persistent en cas d'absence du roster,
sans conférer de droit de déplacement à un sujet non assigné actuellement.

## Identité des créatures (CDC Direction artistique, CB-DA-4)

Un jeton porte `identified` (absent = vrai, forme historique inchangée). Rien d'un jeton `gm`
n'est envoyé aux joueurs ; un jeton public non identifié (`identified: false`, hors PJ) leur
arrive en silhouette : nom `Créature inconnue` / `Unknown creature`, `asset_ref` null,
`source_ref` `codex:npc/unknown` (aussi dans l'ordre d'initiative). Le portrait n'est donc pas
servi par `/assets/{uuid}/file`. REST, historique, reprise WS, TV et MCP passent par la même
projection. Le MJ voit toujours tout.

Création : `identified` absent vaut faux pour une créature (silhouette automatique), vrai pour
un PJ ; le MJ envoie `identified: true` pour un ennemi déjà connu du groupe. PATCH
`/tokens/{uuid}` (WS `token.update`) `{identified}` révèle ou remasque ; MCP
`identify_token` fait de même pour le MJ IA, après un jet d'identification réussi (nature,
arcanes…) : la table ne juge pas quel jet identifie quelle créature, c'est le MJ qui tranche.

Rendu (lot 3) : grille carrée fine, jetons ronds à portrait (anneau or pour le groupe, rouge
pour les créatures), taille selon la créature, mini-barre de PV quand la table les envoie
(PJ ; toutes les créatures pour le MJ), initiales sans portrait, silhouette dessinée par le
navigateur pour une créature non identifiée.

## Murs et vision par personnage

Sur une carte avec murs (CDC Murs, portes, vision et éclairage, lot 3), chaque joueur ne reçoit que ce que voit son
personnage, la télé ce que voit le groupe, le MJ tout ; les zones explorées restent en mémoire. Les outils de brouillard
ci-dessous s'appliquent en plus. Contrat complet : [vision](vision.md).

## Brouillard de guerre

Deux outils MJ complémentaires partagent `state.fog = {enabled, revealed, hidden}`
(détail du mode d'affichage dans [modes.md](modes.md)) :

- `hidden` (peintre de la carte) : liste (100 au plus) de rectangles de cases
  toujours cachés aux joueurs, `{x, y, w, h}`, contenus dans la carte. Commande MJ
  seulement : `PUT /api/v1/sessions/{uuid}/fog` `{fog: [...]}` ou WS `fog.update`
  avec une clé `fog`, plus `operation_id`, `expected_version` ; la liste est
  complète (`[]` retire toutes les zones cachées). `enabled` et `revealed` ne
  changent pas.
- `enabled` / `revealed` (lot 1) : `PATCH /fog` ou WS `fog.update` sans clé `fog` ;
  brouillard actif, tout ce qui n'est pas révélé est caché.

Une case est visible des joueurs et de la TV si elle n'est dans aucune zone
`hidden` et, brouillard actif, si elle est dans une zone `revealed`. Même
autorité, rejeu idempotent et versionnement que les autres commandes de carte.
Un changement de carte rogne les deux listes aux nouvelles dimensions.

Projection joueur : tout pion PNJ/créature dont une case est cachée est retiré
(et donc aussi de l'ordre d'initiative visible). Les personnages joueurs ne sont
jamais cachés. Les rectangles eux-mêmes sont transmis pour dessiner le voile.
L'image de la carte servie aux joueurs et à la TV est masquée côté serveur
(cases cachées en noir) dès qu'il existe une zone cachée ou que le brouillard
est actif.

Migration : les états écrits par la version NAS (`fog` = liste) sont convertis
en `{enabled: false, revealed: [], hidden: <liste>}` par le schéma 9, et lus de
même s'il en reste. Une ancienne opération `PUT /state` sans brouillard garde
son empreinte. Pas d'outil MCP pour les zones `hidden`, comme pour le reste de
l'édition de carte.
