# Scènes préparées, textes d'attente et hors scénario (préparation du scénario, lots 4 et 6)

Source : CDC « Préparation du scénario en amont » v1.0 (validé le 27/11/2026), PS-9 à PS-18. Code :
`rpg_table/scenes.py`, `frontend/src/components/PreparedScenes.tsx`. Tests : `tests/test_scenes.py`,
`tests/test_scenes_browser.py`.

Le contenu est préparé dans le Studio du codex (narration, image, musique, répliques, textes d'attente, voir
rpg-codex `docs/preparation.md`). La table le lit avec son identité de service (`codex:read`, délégation `read` de la
campagne) et ne le montre qu'au MJ tant qu'il n'est pas joué.

## Jouer une scène sans appel IA (PS-9, PS-11)

| Route (`/api/v1/sessions/{id}/scenes…`) | Qui | Effet |
|---|---|---|
| `GET ` | MJ (humain ou MJ IA) | scènes du scénario de la partie avec leur état, scène en cours, hors scénario |
| `GET /{scene}` | MJ | éléments prêts de la scène (texte, fichiers, `played`), nombre de textes d'attente |
| `POST /{scene}/launch` `{operation_id, lang}` | MJ | joue la narration, l'image et la musique préparées : aucun appel au MJ IA |
| `POST /play` `{operation_id, element_id, lang}` | MJ | diffuse un élément de la scène en cours ou du stock (réplique, narration, image, musique) |
| `GET /stage` | membres, TV | scène diffusée : titre, image et musique (avec source, licence et attribution) |
| `GET /files/{element}/{n}` | membres, TV | fichier d'un élément **déjà diffusé** (le MJ prévisualise tout) |

- La narration et les répliques partent comme `narration.published` (fil, sous-titre de la TV, journal du hub) avec
  `prepared.voice` : la TV joue la voix enregistrée, sinon la voix directe habituelle (Piper, puis le navigateur). Une
  voix enregistrée suit les mêmes consentements que la voix du MJ (`voice_enabled`, `X-Voice-Consent`).
- Image et musique forment l'événement public `scene.stage` ; la TV passe l'image préparée devant les médias publiés
  avant et joue la musique en boucle quand le son est activé.
- Un élément absent ou en erreur n'est simplement pas joué ; un codex injoignable n'arrête pas la partie.
- Chaque lancement note l'usage (scène, éléments, PNJ) dans le codex pour le scénario de la partie (PS-15).
- Les fichiers sont relus au lancement et gardés en mémoire (32 fichiers) : les écrans les obtiennent sans attente.

## Pendant la réflexion du MJ IA (PS-10)

Quand un tour part vers gm-agents, la table envoie à tous les écrans (sans les enregistrer) `waiting.started`, puis,
après 0,8 s, des `waiting.text` (temps de lecture de 2,5 à 7 s chacun) : ceux de la scène en cours, puis le stock de
l'univers. Un texte lu n'est plus jamais repris dans la session (liste persistée). Le texte suivant part dès la fin du
précédent ; sans texte restant, l'indicateur « Le MJ réfléchit… » reste affiché sur la musique de la scène. Tout
s'arrête (`waiting.stopped`) dès la première narration du MJ IA, une erreur ou la fin du tour.

## Ajouter en direct et improviser (PS-12 à PS-14)

| Route | Effet |
|---|---|
| `POST /live` `{operation_id, kind: narration\|npc_line, text, npc_id?, lang}` | diffusé tout de suite, puis réintégré dans le codex comme élément préparé « improvisé » de la scène |
| `POST /improvise` `{operation_id, type: npc\|location\|scene, name, description?, lang}` | créé dans la version de la campagne, marqué « improvisé en partie » avec la session et l'auteur (MJ humain ou MJ IA) ; une scène prend place dans l'acte de la scène en cours |

Les écritures vers le codex demandent `codex:write` (client de service `table` du hub) et la délégation `write` que le
hub pose sur la campagne. Le Studio montre ces éléments avec le badge « Improvisé en partie » et un filtre.

## Hors scénario (PS-15 à PS-18)

- Le MJ humain le déclare d'un clic (bouton « Hors scénario », `notes.update`) ; le MJ IA par `POST /off-script`
  `{operation_id, off_script}` ou l'outil MCP `set_off_script`. Les deux voies passent par la même mise à jour des notes.
- La table note l'heure de début et prévient les MJ (`scenario.off`, MJ seul) ; la vue MJ affiche l'alerte et
  `GET /suggestions` : PNJ, lieux et scènes de l'univers encore inutilisés dans ce scénario, ceux du scénario d'abord.
- `GET /scenes` rend `off_script {active, since, minutes, return_delay_minutes, due}` : `due` passe à vrai quand le
  délai réglé par l'hôte (console, 15 min par défaut) est atteint. Le MJ IA s'en sert pour ramener les joueurs au
  scénario principal (rpg-gm-agents). Le délai se compte en temps réel depuis la déclaration.

## Outils MCP

`get_prepared_scenes`, `get_prepared_scene`, `launch_prepared_scene`, `play_prepared_element`, `add_live_content`,
`improvise_element`, `improvise_loot`, `set_off_script`, `get_unused_elements`, `propose_upcoming_element` : voir [api-mcp.md](api-mcp.md).

## Butin (CDC Butin, lot 2 : BU-8, BU-9)

- Un butin préparé (élément `loot` du codex) n'est **jamais diffusé** par la table : `play` répond 404 et la liste
  d'une scène ne le montre pas. Il parvient aux joueurs par l'inventaire du groupe de rpg-characters, quand le MJ ou le
  MJ IA le déclare trouvé.
- `POST /sessions/{id}/scenes/improvise-loot` (outil `improvise_loot`, MJ courant + `table:write`) : butin improvisé
  dans la scène en cours (409 sans scène), écrit dans la version de la campagne du codex avec la session et l'auteur
  (`human_gm` / `ai_gm`). La clé du codex dérive de l'`operation_id` : un renvoi rend la même réponse sans deuxième
  écriture. Rien n'est diffusé. Le MJ IA, qui n'a que la lecture sur le codex, passe par cette route.

## Panneau « À venir » (CDC Accès rapide aux tables, lot 6 : ART-16, ART-17, ART-18)

Code : `rpg_table/upcoming.py`, `frontend/src/components/Upcoming.tsx`. Tests : `tests/test_upcoming.py`,
`tests/test_upcoming_browser.py`. Matière : le codex `GET /universes/{slug}/upcoming` (lot 5) pour la scène en cours et ses
suites directes ; la table y ajoute l'état du panneau dans l'enregistrement de la scène (`upcoming`).

| Route (`/api/v1/sessions/{id}/scenes/upcoming…`) | Qui | Effet |
|---|---|---|
| `GET ?lang=` | MJ (humain ou MJ IA) | `{scene_id, items, history, unavailable}` : narrations, répliques, images, musiques de la scène en cours et de ses suites (ni textes d'attente, ni butin) |
| `POST /validate` `{operation_id, element_id}` | MJ | l'élément est « validé » ; sans validation il apparaît tel que préparé |
| `POST /correct` `{operation_id, element_id, text, lang}` | MJ | corrige le texte d'une narration ou d'une réplique dans le codex (`PATCH …/prepared/{id}`, élément « corrigé à la main », jamais regénéré) ; il apparaît corrigé |
| `POST /propose` `{operation_id, element_id, note?}` | MJ IA seulement | l'élément est signalé au MJ humain (`proposed_by: ai_gm`, note) ; rien n'est joué ni validé ; 409 `no_human_gm` sans MJ humain |

- **Statuts** : `prepared` (préparé), `validated` (validé), `corrected` (corrigé : drapeau du codex), `appeared` (apparu :
  joué ou lancé), `unused` (non utilisé : la scène a changé sans qu'il serve ; il reste dans l'univers pour une séance suivante,
  ART-18, et dans `history`).
- Seul un élément déjà listé se valide, se corrige ou se propose (404 sinon) ; l'image et la musique ne se corrigent pas ici (422,
  Studio du codex).
- **MJ seul** (ART-17) : la liste, les corrections et la notification `upcoming.changed` (visibilité `gm`) ne sortent jamais
  vers un joueur ni la TV (403 par rôle) ; un élément n'arrive aux écrans que par `play` ou `launch`.
- Un codex indisponible rend `unavailable: true` : le panneau le dit, la partie continue.
