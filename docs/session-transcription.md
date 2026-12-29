# Transcription de la séance après coup (saisie vocale, lot 5)

CDC « JDR 4.0 - CDC Saisie vocale avec Whisper » v1.1, lot 5 : SV-12 à SV-14 côté table. La transcription elle-même
(nuit, qui parle, effacement de l'audio) est dans rpg-media : `docs/session-transcription.md` de rpg-media.
Code : `rpg_table/session_recording.py`, `frontend/src/components/SessionRecording.tsx`, `recordSession()` dans
`frontend/src/voice/voiceChat.ts`. Tests : `tests/test_session_recording.py`, `tests/test_session_recording_browser.py`.

## Accord (SV-13)

- **Désactivée par défaut.** Le MJ (compte `gm` : MJ humain ou hôte d'une table au MJ IA) la propose avec « Proposer la
  transcription de la séance ».
- Chaque **joueur de la partie** répond sur son écran : « J'accepte » ou « Je refuse ». Doivent accepter **tous les joueurs de la
  campagne** au hub, connectés ou non, et tout joueur vu connecté ensuite (ni la télé, ni un observateur, ni le MJ), même
  parti entre-temps : un téléphone verrouillé ne sort pas de la liste. Un joueur absent ce soir empêche donc
  l'enregistrement : la transcription ne se fait qu'avec l'accord de chacun.
- Un joueur qui a accepté peut **retirer son accord** à tout moment : c'est un refus.
- L'enregistrement ne tourne que si **tous ces joueurs ont accepté**. Un joueur qui arrive ensuite le
  **suspend** tant qu'il n'a pas répondu ; personne n'est enregistré pendant ce temps.
- **Un seul refus l'arrête pour toute la séance** : la table demande à rpg-media d'effacer tout l'enregistrement
  (audio et texte), et le MJ ne peut plus le reproposer dans cette séance. Si rpg-media ne répond pas, l'effacement est
  réessayé en tâche de fond (30 s, 1 min, 2 min… jusqu'à toutes les heures, environ 6 h en tout), et la fin de partie l'efface au lieu de le fermer : un enregistrement refusé n'est jamais
  transcrit. Limite connue : si la table redémarre avant que l'effacement réussisse, ou si rpg-media reste injoignable
  plus de 6 h, rpg-media finit par fermer l'enregistrement oublié et le transcrire.
- Les réponses vivent en mémoire, par séance : un redémarrage de la table arrête l'enregistrement.
- Tous les écrans, télé comprise, montrent « ● Séance enregistrée pour la transcription » tant qu'elle tourne.

## Enregistrement (SV-12)

- Seuls les écrans **entrés dans le chat vocal avec un micro** enregistrent : la télé du salon (« Salon »), les joueurs
  à distance, le MJ. Sans chat vocal, rien n'est enregistré.
- L'écran enregistre une copie de son micro, **ouverte seulement quand la table l'entend** : micro coupé, touche relâchée
  en « appuyer pour parler », échange privé avec le MJ ou extrait dit au MJ IA, c'est du silence. Un morceau refusé
  (partie en pause, joueur arrivé qui n'a pas répondu) arrête ce micro ; il repart 30 s plus tard si c'est encore « on ». Un morceau d'une minute (Opus 32 kbit/s)
  part à `POST /api/v1/sessions/{id}/recording/pieces` ; l'appareil n'en garde rien. Arrêt (refus, fin, micro perdu) :
  le morceau en cours est jeté.
- La table relaie chaque morceau à rpg-media avec **qui parle** : le compte du joueur et le nom de son personnage, « MJ »,
  ou « Salon » pour la télé (rattachée au MJ de la campagne, la télé n'ayant pas de compte). Elle n'écrit l'audio ni sur
  disque, ni en base, ni dans un journal.
- **Fin de séance** (`POST …/end`) : l'enregistrement est fermé, rpg-media le transcrit la nuit et efface l'audio.

## API

| Route | Qui | Rôle |
|---|---|---|
| `GET …/recording` | tout écran de la partie (télé comprise) | `{"state": "off"\|"asking"\|"waiting"\|"on"\|"refused"\|"closed", "mine": true\|false\|null, "accepted", "expected", "role"}` |
| `POST …/recording/request` | MJ | Propose ; `409 recording_refused` / `recording_closed` ensuite. |
| `PUT …/recording/consent` | joueur | `{"accept": true\|false}` ; `409 recording_not_requested` avant la proposition. |
| `POST …/recording/pieces` | écran du chat vocal (joueur, MJ, télé) | `{"started_at", "audio": "<base64>"}`, 2 Mio au plus ; `409 recording_off` hors état `on` (l'écran arrête). |
| `GET …/recording/transcripts[/{id}]` | MJ (compte) | Les transcriptions de la campagne, relues dans rpg-media ; un joueur reçoit 403. |

Trame WebSocket éphémère `recording.updated` `{"state"}` à chaque changement : chaque écran relit son état (et à chaque
présence, un joueur qui arrive change qui doit répondre).

## Lecture par le MJ (SV-14)

« Transcriptions des séances », sous la mémoire de campagne de l'écran du MJ : chaque séance, son statut (en attente
cette nuit, transcrite, échec) et, une fois faite, le texte horodaté avec qui parle. Le MJ IA le lit par le MCP de
rpg-media (`get_session_transcript`) pour la mémoire de campagne (MC-21).
