# Carnet du joueur (CDC « Carnet du joueur », lot 1)

Onglet « Carnet » de l'écran du joueur (390 px, une main) : mes entrées filtrables par type, le carnet de groupe, la
recherche (sans casse ni accents), l'écriture ou la dictée d'une note enregistrée au fil de l'eau, le partage d'un geste
(groupe ou un joueur) et les documents que le MJ remet (CJ-1, CJ-4, CJ-6, CJ-7, CJ-10, CJ-11). Les entrées vivent dans
rpg-characters (contrat : `docs/notebook.md` de ce dépôt, lot 0 et « Relais de la table »).

## Relais au nom du joueur

Le navigateur n'a qu'un jeton d'audience `rpg-table`. Le serveur de la table appelle rpg-characters avec son jeton de
service muni de `characters:read` et `characters:state` et l'en-tête `X-Acting-Sub: <sub>` (`Sources.notebook`).

- `<sub>` est **toujours** le sujet vérifié du jeton `rpg-table` de la connexion ; le personnage est celui que le hub
  donne à ce joueur dans la partie. Le client n'envoie ni l'un ni l'autre (corps et paramètres inconnus : 422).
- Réservé au joueur de la partie : le MJ, la télé et un compte hors partie reçoivent 403/404 sans appel à rpg-characters.
- Les refus de rpg-characters (404, 409, 422, 429) passent tels quels ; tout le reste devient 503.

| Route (`/api/v1/sessions/{id}`) | Effet côté rpg-characters |
|---|---|
| `GET /notebook?scope=mine\|group&q=&kind=&limit=&offset=` | `GET /characters/{id}/notebook` ou `GET /campaigns/{slug}/notebook` |
| `POST /notebook` | `POST /characters/{id}/notebook` (`operation_id`, `kind`, `title`, `content`, `visibility`, `shared_with`, `from_draft`) |
| `PATCH /notebook/{uuid}` | `PATCH /notebook/{uuid}` (`expected_version` obligatoire ; modifier, partager, reprendre) |
| `DELETE /notebook/{uuid}?expected_version=` | `DELETE /notebook/{uuid}` |
| `GET`/`PUT`/`DELETE /notebook/drafts` | brouillons du joueur (la note en cours ; `entry_id` pour une modification) |

## Aucune entrée dans la salle

Les entrées ne passent que par la réponse REST adressée au demandeur : jamais dans l'état ni dans un événement WebSocket
diffusé (télé, MJ, autres joueurs). La dictée passe par le bouton « Maintenir pour parler » (service de transcription de la table, voir
`saisie-vocale.md`) ; service indisponible, elle se replie sur l'API vocale du navigateur, sinon sur le clavier.

## Documents remis par le MJ (CJ-4)

Le MJ humain coche « Remettre comme document » (titre obligatoire) sur un message privé (`chat.send` avec `to` et
`document_title`). La table relaie **le MJ** (`X-Acting-Sub` = son sujet) : `POST /characters/{id}/notebook`,
`kind=document`, `visibility=private`, `operation_id` = celui du message (un renvoi ne crée pas de doublon). Le dépôt se
fait avant le message : s'il échoue, rien n'est envoyé. Réservé au MJ humain, vers un joueur ayant un personnage (403
sinon : joueur, MJ IA, destinataire `gm` ou absent).

Le destinataire seul reçoit `notebook.document` (`entry_id`, `title`, jamais le texte ; éphémère, sans seq) : ni les
autres joueurs, ni le MJ, ni la télé (`state.audience_event`). Il lit le document dans l'onglet Carnet ; un document
se partage ou se supprime, il ne se réécrit pas. Un document remis par le MJ IA n'est pas dans ce lot.

Passage de la démo de recette : sans objet à ce lot (le lot 4 du CDC l'ajoute).

## Export PDF du carnet (CDC Exports PDF, lot 1 : PDF-3, PDF-4, PDF-10)

`GET /api/v1/sessions/{ident}/notebook/pdf?lang=fr|en&ink=normal|light` relaie `GET /api/v1/characters/{uuid}/notebook/pdf`
de rpg-characters pour le personnage assis du joueur connecté (même résolution et même sujet `X-Acting-Sub` que les autres
routes du carnet : jamais un paramètre du client, qui ne peut envoyer que `lang` et `ink`). Le MJ, la télé et un compte sans
personnage reçoivent 403 avant tout appel ; un refus de rpg-characters (403, 404) passe dans l'enveloppe d'erreur commune.
Le PDF est renvoyé tel quel, en mémoire (16 Mio au plus, `%PDF` et `application/pdf` vérifiés), avec `Content-Disposition`
et `Cache-Control: no-store` ; rien n'est écrit sur disque. Écran : bouton « Exporter en PDF » / « Export as PDF » et choix
de l'encre dans l'onglet Carnet ; la langue est celle de la table.
