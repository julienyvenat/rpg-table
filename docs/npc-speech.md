# Un PNJ parle à la table

CDC « Identité visuelle et sonore des PNJ et monstres » v1.0, lot 5 (S-1 à S-6). Code : `rpg_table/npc_speech.py`,
`frontend/src/components/NpcPortrait.tsx`, `frontend/src/hooks/useVoice.ts`. Tests : `tests/test_npc_speech.py` (vrai
hub, codex et media simulés), `tests/test_npc_speech_browser.py` (Chromium). Bloc identité : `docs/npc-identity.md` de
rpg-codex ; voix clonée d'une réplique improvisée : `docs/npc-identity.md` de rpg-gm-agents.

## Faire parler un PNJ

`POST /api/v1/sessions/{id}/npc/say` (MCP `say_npc_line`), MJ courant (humain ou MJ IA), `operation_id` stable :
`{npc_id, key? | text?, to?, lang}`. `npc_id` est un PNJ (`npc/<slug>`) ou un type de créature (`monster/<slug>`).
La table lit le bloc identité dans le codex (vue MJ, gardé 60 s) et diffuse aussitôt :

| Cas | `voice` | Audio |
| --- | --- | --- |
| S-2 : réplique fétiche (`key`, ou `text` identique) enregistrée avec la voix actuelle | `line` | fichier relayé par le codex, sans synthèse |
| S-3 : réplique improvisée du MJ IA, PNJ avec voix confirmée | `live` | voix clonée rattachée par gm-agents (`attach_npc_voice`), attendue `TABLE_NPC_VOICE_WAIT` s (8) au plus |
| S-5 : créature muette (`speaks: false`) | `cry` | cri confirmé ; texte affiché : celui du MJ, sinon le titre du cri |
| S-4 : pas de voix (aucune confirmée, MJ humain qui improvise, réplique pas encore enregistrée, codex indisponible) | `narrator` | voix du narrateur |

Le tour n'attend jamais : la réplique est publiée tout de suite (`narration.published` avec `speaker` et
`npc: {id, portrait, voice, wait_ms?, animated?}`), et l'écran affiche texte et portrait. Si l'audio du PNJ manque ou
arrive trop tard, `GET …/npc/{event}/audio` répond 404 et l'écran lit la réplique avec la voix du narrateur (`/voice`,
puis la voix du navigateur), comme toute narration.

**Portrait animé** (ID-14, CDC v1.2) : `animated: true` seulement pour une réplique fétiche pré-générée (`line`) dont
le portrait est montré et que le codex dit animée pour le portrait et l'audio actuels (vidéo faite la nuit par
rpg-media, [codex](https://github.com/julienyvenat/rpg-codex/blob/main/docs/npc-identity.md)). La TV joue alors la
vidéo (`GET …/npc/{event}/animation?view=tv`, WebM VP9, sans son, l'audio reste celui de la réplique), puis revient au
portrait fixe. Une réplique improvisée (`live`), un cri, la voix du narrateur ou une réplique de scénario gardent le
portrait fixe, comme la TV quand la vidéo manque (404), quand le mouvement réduit est demandé ou sur un appareil lent
(2 cœurs ou 2 Go au plus). Les autres écrans montrent toujours le portrait fixe.

Une réplique de scénario préparée (`play_prepared_element`) et une réplique ajoutée en direct (`add_live_content`)
portent aussi `npc` (portrait), avec leur audio habituel.

`GET /api/v1/sessions/{id}/npc/lines?npc_id=…&lang=` (MJ seul) liste les répliques fétiches à faire dire ; la vue MJ
les propose sous « Voix » dans le contenu préparé, avec le cri d'une créature muette.

## Réplique privée (S-6, COM-4)

Avec `to` (sujet du joueur ou `characters:character/<uuid>`), la réplique devient un chuchotement du MJ :
`chat.message` privé, texte `Nom : « … »`, vu par son seul destinataire (et les MJ). Son audio suit les règles des
chuchotements : seulement l'audio privé déclaré du destinataire, jamais la TV ni un autre joueur.

## Fichiers et visibilité

| Route | Règle |
| --- | --- |
| `GET …/npc/{event}/audio?view=` | mêmes droits que la voix du MJ (`/voice`) : réplique publique sur la TV seulement, privée chez son destinataire ; voix activée pour la session et `X-Voice-Consent: true` |
| `GET …/npc/{event}/portrait?view=` | portrait confirmé : un joueur ou la TV seulement si la présence du PNJ lui est révélée dans la campagne (ID-2) au moment de la réplique ; le MJ toujours (hors TV) ; jamais un type de créature pour un joueur (CB-DA-4) |
| `GET …/npc/{event}/animation?view=` | portrait animé (ID-14) d'une réplique `line`, aux règles du portrait ; relayé du codex (`media/animation/<clé>`), jamais gardé ; 20 Mo au plus ; 404 sinon |
| `POST …/npc/{event}/voice` (`attach_npc_voice`) | MJ courant ; voix (`type: voice`, WAV/MP3) de rpg-media appartenant à cette campagne |

Rien du bloc identité « MJ seul » ne sort vers un joueur : ni prompt, ni description de voix, ni transcription, ni
réplique non dite. Seule la réplique dite est diffusée. Droits relus après chaque téléchargement.
