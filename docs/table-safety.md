# Garde-fous de table (CDC « Garde-fous de table », lots 2, 3 et 6)

Côté gm-agents : `rpg-gm-agents/docs/table-safety.md`. Code de la table : `rpg_table/guard.py`.

## Carte X (GF-8 à GF-11)

- **Qui la joue** : tout participant humain, joueur ou MJ. Bouton « ✕ Carte X » de l'écran joueur, commande WebSocket `x_card.play` avec un payload vide. La TV et les services sont refusés.
- **Anonymat pour tous, hôte compris** :
  - l'activité `x_card.played` est publique, avec un payload vide : chacun voit seulement qu'une carte a été jouée, et quand (`created_at`) ;
  - elle est enregistrée sous l'identité `service/table`, et la commande ne produit aucune ligne `ws.command` ;
  - elle est traitée dans un contexte de journal sans `user_id` et sous un identifiant de requête du serveur ; le rôle vient de la connexion, revérifiée dans les 60 dernières secondes, donc aucun appel au hub n'est daté de la carte (un joueur retiré de la séance peut encore jouer une carte pendant ces 60 s au plus) ;
  - la réponse `x_card.applied` de gm-agents n'est pas rangée sous l'action du tour suivant : son auteur n'a pas forcément joué la carte ;
  - un plafond de fréquence en mémoire (celui des autres commandes) évite le spam, sans ligne de journal ;
  - aucune route REST, MCP ou WebSocket ne rend son auteur, et la base ne le garde pas.
- **Avec le MJ IA** : la carte reste en attente dans l'état de la console. `guard.x_card` est un compteur : une carte jouée pendant le tour qui porte la précédente n'est jamais perdue. Le tour de jeu suivant part avec `x_card: true`.
  - gm-agents change de direction et répond `x_card.applied` ; seules les cartes envoyées avec ce tour sont alors levées.
  - Un tour sans narration, par exemple une question de règles, la laisse en attente.
- **Avec un MJ humain** (aucun lien au MJ IA ni Claude d'un membre) : `x_card.played` est réservé au MJ (visibilité `gm`) et lui sert de notification discrète, sans auteur ; rien n'est mis en attente.

## « Corriger » (GF-12, GF-13)

- **Envoi** : `POST /api/v1/sessions/{id}/corrections` `{operation_id, character_ref, text (≤ 300), lang}`, par le joueur de ce personnage, parties avec MJ IA. Le tour `correction` passe par la file habituelle des actions.
- **Correction appliquée** : gm-agents réécrit sa dernière narration et émet `correction.applied {replaces_turn_id}`. Les narrations de ce tour sont marquées `retracted`, avec un `narration.retracted` par narration. Les écrans affichent la nouvelle version.
- **Correction refusée** : elle contredit les faits établis. gm-agents émet `correction.refused {reason}` et une phrase de narration.
  - La console de l'hôte propose alors « Appliquer quand même » : `POST console/corrections/{action}/force`.
  - Ce tour `correction_forced` est fait au nom de l'hôte, pour le même personnage.
- Une correction ne prend jamais d'instantané : l'hôte annule toujours le tour de jeu d'origine.

## Instantané par tour et « Annuler le dernier tour » (GF-14, GF-15)

**Instantané.** Avant chaque tour du MJ IA (action d'un joueur ou jet caché narré), la table prépare dans l'état de la console (`guard.next`) :
- l'action ;
- le rang du journal (`seq`) ;
- le dernier `StateEvent` : positions, PV et états des PNJ, combat, ressources de tour, mode ;
- la version de la fiche de chaque PJ dans rpg-characters, lue en parallèle (2 s au plus). Une fiche illisible est notée, jamais bloquante.

L'instantané ne devient le tour annulable (`guard.undo`) que si gm-agents annonce un tour de jeu (`intent` action ou rôle). Une question de règles, un texte ignoré ou un échec avant l'intention laissent le tour précédent annulable, comme dans gm-agents. Si l'instantané est en panne, le tour part quand même, mais il n'est pas annulable : on ne restaure jamais un tour plus ancien à sa place.

**Annulation.** `POST console/undo-turn` `{operation_id}`, réservé à l'hôte. Elle se fait sous le verrou de la salle : aucune action n'entre ni ne démarre pendant ce temps, et deux annulations ne se croisent pas. La partie doit être en cours.
1. **gm-agents** : `POST /sessions/{gm}/turns/{turn}/rewind` efface la transcription du tour (mémoire de séance) ; ce tour n'avait pas encore été versé dans la mémoire de campagne. En cas de refus, rien n'a changé.
2. **Fiches des PJ**, en parallèle, 2 s au plus chacune : chaque fiche revient à sa version d'avant (`revert_state` de rpg-characters : PV, PV temporaires, conditions, épuisement, emplacements, ressources, objets consommés). Une fiche qui n'a pas pu revenir est rendue dans `unrestored` et signalée à la table, sans bloquer.
3. **Table** : elle reprend l'état de l'instantané (`state.updated`, `change.type = turn.undone`, reçu rejouable), puis annonce `turn.undone {since_seq, unrestored}`.

La partie revient à l'état d'avant ce tour, y compris ce qui a changé depuis (un déplacement fait après le tour, par exemple) ; la confirmation de l'hôte le dit. Les écrans barrent le jeu qui a suivi `since_seq` (jets, récit, effets), mais pas le chat ; le journal garde tout. Une reprise après un échec en cours de route repart de la version courante de chaque fiche. L'instantané est consommé : un seul tour est annulable. 409 `turn_running` tant qu'un tour est en file ou en cours.

**Mesure.** En test, l'annulation est appliquée en moins de 2 s (GF-14), services en bonne santé. Les appels réseau sont bornés : rewind de gm-agents (2 s), puis fiches en parallèle (2 s chacune). Un 409 de gm-agents (tour déjà relevé, ou plus le dernier) lève l'instantané : 409 `undo_unavailable`. Une fiche coupée par le délai peut avoir été restaurée quand même ; elle est signalée, et une nouvelle annulation n'est plus possible.

**Limites v1.**
- Un jet caché demandé par le tour annulé reste dans la liste des jets cachés : l'hôte peut l'annuler.
- Le journal de séance du hub garde les narrations publiées.
- Claude MJ (passerelle) n'a pas encore d'instantané par tour (lot 7).
- Une ressource « une fois par tour » déjà utilisée pendant le tour annulé reste marquée utilisée pour ce tour dans rpg-characters.
- Les tables annexes (zones posées, scènes préparées, résolutions des règles) ne sont pas remises en arrière ; l'état de la table (jetons, combat, PV et états des PNJ) l'est.

## Journal de la console de l'hôte (lot 6, GF-24)

Le journal de la console (`GET console/journal`, hôte seul ; joueurs, TV et MJ IA refusés) range sous `kind: safety` (filtre
« Garde-fous ») tout ce que les garde-fous ont fait pendant la partie :

| `type` | `actor` | Résumé |
|---|---|---|
| `x_card.played` | `anonymous`, `actor_sub: null` | « Carte X jouée (anonyme) » : jamais d'auteur, même pour l'hôte (GF-10) |
| `correction.requested` | `player`, son sujet | « Correction demandée : … » ; l'interface nomme le joueur pour l'hôte |
| `correction.applied`, `correction.refused` | `ai` | Issue donnée par gm-agents, avec la raison d'un refus |
| `correction.forced` | `host` | « Appliquée quand même » (GF-13) |
| `narration.replaced` | `ai` | Ancienne narration retirée des écrans par une correction appliquée |
| `review.refused` | `ai` | Relecture d'un tour (lots 4 et 5) : « tour réécrit », « passage retiré » ou « refus tardif, corrigé dans ce tour » (étage 2 trop lent), avec les motifs (PNJ mort, PNJ absent de la scène, secret pas encore révélé, thème en ligne, thème voilé décrit) ; jamais un nom ni un thème |
| `turn.undone` | `host` | « Dernier tour annulé par l'hôte », avec le nombre de fiches non restaurées |

Le journal relit les écritures déjà durables de la table, il ne copie rien. Chaque correction appliquée devient aussi un cas
proposé du banc d'évaluation de gm-agents (rpg-gm-agents `docs/bench.md`).
