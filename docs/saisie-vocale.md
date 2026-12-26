# Saisie vocale (CDC « Saisie vocale avec Whisper », lot 2)

SV-1, SV-2, SV-7, SV-8, SV-9 et SV-11 côté table. Le service de transcription est celui du lot 1 de rpg-media
(`docs/transcription.md` de ce dépôt-là, contrat inchangé) ; la table ne fait que le relayer.

## `POST /api/v1/sessions/{session}/transcription`

Joueur ou MJ connecté avec son compte (jamais la télé ni un jeton de service), membre de la séance, séance ouverte ou non.

```json
{"lang": "fr", "audio": "<base64>"}
```

| Champ | Règle |
|---|---|
| `lang` | `fr` (défaut) ou `en`, la langue de l'écran du joueur. |
| `audio` | Enregistrement du micro en base64, **2 Mio** au plus (30 s) : WebM/Opus, Ogg, MP4/AAC ou WAV. |

Rien d'autre n'est accepté (`validation_error`) : ni `vocabulary`, ni `player_sub`, ni `campaign_ref`. La table les calcule
elle-même, avec le jeton de service (`media:generate`) :

- `player_sub` : le sujet du jeton vérifié ; `campaign_ref` : celui de la séance ;
- `vocabulary` (**SV-8**) : calculé par `VoiceTranscription.vocabulary` (chat vocal, `rpg_table/voice_transcription.py`) : noms des
  personnages de la séance, puis titres des entrées `npc` et `place` du carnet du joueur en dernier (projection joueur, jamais la
  vue MJ ; Whisper ne garde que la fin d'une invite trop longue) ; 100 noms au plus, 80 caractères, sans doublon. Un carnet ou un
  personnage qui ne répond pas n'empêche jamais la dictée : il manque seulement au vocabulaire.

Réponse `200`, `Cache-Control: no-store` : `{text, lang, provider, model, external}`, telle que rpg-media la rend.

### Erreurs

Statut et `error.code` de rpg-media, rendus tels quels pour `413 audio_too_large`, `422 audio_too_long`, `422 audio_invalid`,
`429 transcription_quota_exceeded`, `503 transcription_saturated`, `503 transcription_unavailable`, `503 hub_unavailable`.
Tout le reste (rpg-media injoignable, jeton refusé, réponse illisible) devient `503 transcription_unavailable`. L'audio est
aussi vérifié avant d'être relayé (base64 valide, 2 Mio) ; `401`/`403` comme les autres routes de la table.

## Écran

`frontend/src/components/Dictation.tsx`. Un bouton **à maintenir** (pointeur, ou Espace/Entrée) enregistre avec
`MediaRecorder` (30 s au plus) ; au relâchement, l'audio part à la route ci-dessus.

- **Chat de la partie** (SV-1, SV-7) : la phrase revient dans un encadré « Vérifiez ce que vous avez dit », à corriger puis
  envoyer, ou à annuler (rien ne part). L'envoi prend **le chemin du message écrit** : le message du salon (`POST …/chat`),
  ou, à une table au MJ IA, l'action « Agir avec le MJ IA » comme le texte tapé. Option « Envoyer directement ce que je dis,
  sans le relire » : réglage gardé par joueur dans ce navigateur (`localStorage`, clé `rpg-table-dictation-direct:<sujet>`) ;
  si l'envoi échoue, la phrase reste en vérification.
- **Carnet** (SV-2) : le même bouton remplace la dictée du navigateur ; la phrase s'ajoute à la note, relue dans le champ
  avant « Enregistrer ».
- **Repli (SV-11)** : service saturé, en panne ou réseau coupé → reconnaissance vocale du navigateur (`SpeechRecognition`, on
  reparle), sinon message court « Écrivez au clavier ». Les refus (trop long, illisible, quota) vont directement au clavier
  avec leur message. Micro refusé par le navigateur : message clair. Le clavier reste toujours disponible.
- FR et EN selon `?lang=`.

## SV-9 : aucune trace

L'audio ne vit qu'en mémoire, côté navigateur (le micro est rendu dès le relâchement) comme côté table (`Transcription`
ne l'écrit pas, ne le journalise pas ; les journaux de la table ne portent ni l'audio ni le texte). `tests/test_transcription.py`
le vérifie dans les journaux et les fichiers.

## Tests

`tests/test_transcription.py` (relais, jeton, noms connus, codes, audio refusé avant relais, carnet en panne, aucune trace) ;
`tests/test_dictation_browser.py` (390 px, FR et EN : maintenir/relâcher, correction, annulation, envoi direct et réglage gardé,
repli navigateur puis clavier, refus du micro, carnet). Tests de la table : `MEDIA_TRANSCRIPTION_PROVIDER=fake` côté rpg-media.
