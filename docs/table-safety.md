# Garde-fous de table (CDC « Garde-fous de table », lots 2 et 3)

Côté gm-agents : `rpg-gm-agents/docs/table-safety.md`. Code de la table : `rpg_table/guard.py`.

## Carte X (GF-8 à GF-11)

- **Qui la joue** : tout participant humain, joueur ou MJ. Bouton « ✕ Carte X » de l'écran joueur, commande WebSocket `x_card.play` avec un payload vide. La TV et les services sont refusés.
- **Anonymat pour tous, hôte compris** :
  - l'activité `x_card.played` est publique, avec un payload vide : chacun voit seulement qu'une carte a été jouée, et quand (`created_at`) ;
  - elle est enregistrée sous l'identité `service/table`, et la commande ne produit aucune ligne `ws.command` ;
  - aucune route REST, MCP ou WebSocket ne rend son auteur, et la base ne le garde pas.
- **Avec le MJ IA** : la carte reste en attente dans l'état de la console (`guard.x_card`). Le tour de jeu suivant part avec `x_card: true`.
  - gm-agents change de direction et répond `x_card.applied` ; la carte est alors levée.
  - Un tour sans narration, par exemple une question de règles, la laisse en attente.
- **Avec un MJ humain** : l'annonce `x_card.played` lui sert de notification discrète, sans auteur.

## « Corriger » (GF-12, GF-13)

- **Envoi** : `POST /api/v1/sessions/{id}/corrections` `{operation_id, character_ref, text (≤ 300), lang}`, par le joueur de ce personnage, parties avec MJ IA. Le tour `correction` passe par la file habituelle des actions.
- **Correction appliquée** : gm-agents réécrit sa dernière narration et émet `correction.applied {replaces_turn_id}`. Les narrations de ce tour sont marquées `retracted`, avec un `narration.retracted` par narration. Les écrans affichent la nouvelle version.
- **Correction refusée** : elle contredit les faits établis. gm-agents émet `correction.refused {reason}` et une phrase de narration.
  - La console de l'hôte propose alors « Appliquer quand même » : `POST console/corrections/{action}/force`.
  - Ce tour `correction_forced` est fait au nom de l'hôte, pour le même personnage.
- Une correction ne prend jamais d'instantané : l'hôte annule toujours le tour de jeu d'origine.

## Instantané par tour et « Annuler le dernier tour » (GF-14, GF-15)

**Instantané.** Avant chaque tour de jeu du MJ IA (action d'un joueur ou jet caché narré), la table garde dans l'état de la console (`guard.undo`) :
- l'action ;
- le rang du journal (`seq`) ;
- le dernier `StateEvent` : positions, PV et états des PNJ, combat, ressources de tour, mode ;
- la version de la fiche de chaque PJ dans rpg-characters, lue en parallèle (2 s au plus). Une fiche illisible est notée, jamais bloquante.

**Annulation.** `POST console/undo-turn` `{operation_id}`, réservé à l'hôte :
1. **gm-agents** : `POST /sessions/{gm}/turns/{turn}/rewind` efface la transcription du tour (mémoire de séance) ; ce tour n'avait pas encore été versé dans la mémoire de campagne. En cas de refus, rien n'a changé.
2. **Fiches des PJ** : chaque fiche revient à sa version d'avant (`revert_state` de rpg-characters : PV, PV temporaires, conditions, épuisement, emplacements, ressources, objets consommés). Une fiche qui n'a pas pu revenir est rendue dans `unrestored` et signalée à la table, sans bloquer.
3. **Table** : elle reprend l'état de l'instantané (`state.updated`, `change.type = turn.undone`, reçu rejouable), puis annonce `turn.undone {since_seq, unrestored}`.

Les écrans barrent tout ce qui a suivi `since_seq` (jets, récit) ; le journal le garde. L'instantané est consommé : un seul tour est annulable. 409 `turn_running` tant qu'un tour est en file ou en cours.

**Mesure.** En test, l'annulation est appliquée en moins de 2 s (GF-14).

**Limites v1.**
- Un jet caché demandé par le tour annulé reste dans la liste des jets cachés : l'hôte peut l'annuler.
- Le journal de séance du hub garde les narrations publiées.
- Claude MJ (passerelle) n'a pas encore d'instantané par tour (lot 7).
