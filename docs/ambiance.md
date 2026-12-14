# Pupitre d'ambiance — lecteur, fondus, curseurs, ducking et pupitre du MJ

CDC « Pupitre d'ambiance » v1.0, lots 1 à 3 (PA-1 à PA-3, PA-5 à PA-9, PA-13). Code : `rpg_table/ambiance.py`,
`frontend/src/audio/mixer.ts`, `frontend/src/hooks/useAmbiance.ts`, `frontend/src/components/Ambiance.tsx`. Tests :
`tests/test_ambiance.py` et `tests/test_ambiance_auto.py` (vrai hub, rpg-media et codex simulés), `tests/test_ambiance_browser.py` (Chromium). Source musicale :
la bibliothèque libre de rpg-media (lot 0, `docs/library.md` de rpg-media).

## L'ambiance est un état de la table

`state.ambiance` vit dans l'état versionné : chaque écran la reçoit par `state.updated` et la retrouve dans son
snapshot à la reconnexion. Le serveur décide ; chaque écran joue (tolérance de quelques centaines de ms entre la TV et
les écrans à distance).

| Champ | Contenu |
|---|---|
| `ambiance` | `narration`, `exploration`, `combat` (modes), `calme`, `tension`, `mystere`, `victoire`, `repos` (tons), `taverne` — vocabulaire de la bibliothèque |
| `track` | piste précise `track/<slug>` choisie au pupitre, sinon `null` |
| `manual` | `true` quand le MJ humain a choisi au pupitre |
| `music` | `playing` ou `stopped` (musique coupée au pupitre) |
| `locked` | ambiance verrouillée par le MJ (PA-9) |
| `tv` | curseurs de la TV `{music, sfx, voice}`, 0 à 100 (70, 80, 100 par défaut) |
| `scene_id` | scène lancée dont l'ambiance préparée joue (lot 2), sinon `null` |

**Automatique par défaut (PA-1, lot 2).** Ce qui change l'ambiance tout seul, sans piste ni choix manuel :

- un changement de mode (MJ, MJ IA, console de l'hôte) met l'ambiance du mode ;
- un combat qui commence (`combat/start`) met `combat` ; sa fin (`combat/end`) ramène `exploration`, même si le MJ
  n'a pas encore changé de mode ;
- une scène lancée (`scenes/{id}/launch`) ou sa musique jouée (`scenes/play`) met son **ambiance préparée** (PA-2) :
  le ton de sa musique préparée (`data.ambiance` de rpg-codex : calme, tension, mystere, victoire, repos ou taverne) et
  `scene_id`. Sans ton, l'ambiance reste et seule la musique préparée joue ; sans musique préparée, l'ambiance reste et ne suit plus
  la scène précédente (`scene_id` à `null`).
  Écriture séparée de la scène (`change: {type: ambiance.scene}`), d'opération dérivée du lancement : un lancement
  rejoué ne change rien deux fois, et un échec ne bloque jamais la scène.

Un autre changement d'ambiance ou de piste (mode, combat, pupitre, MJ IA) remet `scene_id` à `null` ; le verrou, la
musique coupée ou relancée et les curseurs de la TV le gardent. Une ambiance verrouillée ne bouge plus jusqu'à sa
libération (PA-9), ni par le mode, ni par le combat, ni par une scène : une scène lancée pendant le verrou ne joue donc
pas sa musique préparée. Si le suivi de la scène échoue (base occupée, données inattendues), l'événement
`ambiance.scene_failed` est journalisé et la scène reste lancée.

## Commandes

| REST | WebSocket | Qui | Effet |
|---|---|---|---|
| `POST /api/v1/sessions/{id}/ambiance/audio` `{operation_id, expected_version, ambiance?, track?, music?, locked?, tv?}` | `ambiance.audio` | MJ | `state.updated` avec `change: {type: ambiance.audio, fields}` ; reçu idempotent comme les autres commandes versionnées |
| `POST /api/v1/sessions/{id}/ambiance/sfx` `{operation_id, track}` | `ambiance.sfx` | MJ | bruitage de la bibliothèque (`kind: sfx`) : événement public éphémère `ambiance.sfx {track}`, sans `seq`, jamais rejoué ; la même `operation_id` rend le même reçu sans second bruitage |
| `GET /api/v1/sessions/{id}/ambiance/library?view=` | — | membre, TV | catalogue relayé (pistes disponibles : id, type, ambiances, style, titre, auteur, durée, licence, crédit FR/EN), relu au plus toutes les 5 min |
| `GET /api/v1/sessions/{id}/ambiance/tracks/{slug}?view=` | — | membre, TV | MP3 de la piste, relayé en flux avec l'identité de service de la table (`media:read`) ; l'en-tête `Range` est transmis (206), Safari et iOS lisent l'audio par plages |

`track` doit être une musique de la bibliothèque (422 sinon ; acceptée sans contrôle si rpg-media est absent).
`state.replace` (`PUT /state`) ne touche jamais l'ambiance : seules ces commandes la changent.
À ne pas confondre avec l'ambiance **lumineuse** de la carte (`POST …/ambiance`, WS `ambiance.set`, `vision.ambiance`,
voir [vision](vision.md)) : le pupitre sonore utilise `…/ambiance/audio` et `ambiance.audio`.

**Droits (tests par rôle).** Un joueur reçoit 403 ; la TV, même ouverte avec le compte du MJ, ne pilote rien (403
en WebSocket). Le **MJ IA** (jeton de service, outil MCP `set_music_ambiance`) ne choisit que `ambiance` ou `track`,
jamais une ambiance verrouillée (409 `ambiance_locked`), et ne relance jamais une musique coupée ; verrou, musique et
curseurs de la TV lui renvoient 403 `human_gm_required`. **Devant un MJ humain, il ne fait que suggérer** : dans une
campagne à MJ humain, la table refuse son changement (409 `human_gm_present`) et sa suggestion arrive par la
consultation « Scène » (`suggestion.music`), que le MJ applique d'un bouton (« Appliquer l'ambiance suggérée ») ;
quand l'hôte reprend la main d'une partie du MJ IA, celui-ci est suspendu (409 `ai_gm_suspended`). Le
**pupitre** (PA-8) est réservé au MJ humain, hôte compris (PA-6 : « le MJ ou l'hôte règle les curseurs de la TV »).

## Ce que joue un écran

Musique, par priorité : la piste choisie au pupitre ; sinon, hors choix manuel du MJ, l'ambiance publiée en
exploration ou, tant que `scene_id` est la scène affichée, la musique préparée de la scène (PA-2) ; sinon la **première
musique de la bibliothèque** pour l'ambiance (même choix sur tous les écrans). Un combat remplace donc la musique de la
scène par celle du combat, en fondu. Juste après un lancement, l'état arrive souvent avant la scène diffusée : l'écran
attend celle-ci (même `scene_id`) pour n'enchaîner qu'un fondu, vers la musique préparée. `music: stopped` coupe en fondu. Le crédit de la piste (CC BY) s'affiche.

- **TV** : joue après « Activer le son » ; ses curseurs sont ceux de `state.ambiance.tv`.
- **Joueur à distance** : case « Ambiance sur cet appareil » et trois curseurs gardés dans le navigateur
  (`localStorage`) ; ils ne sont jamais envoyés au serveur et n'agissent pas sur la TV. Après un rechargement, le
  navigateur exige un nouveau geste : l'écran affiche « ▶ Activer le son ».
- **Tablette du MJ** : pupitre seulement, aucun son (la TV l'entend).

## Mixeur (`mixer.ts`)

Web Audio : bus musique → étage de ducking → sortie, bus bruitages → sortie ; la voix suit le curseur « voix »
(volume de l'élément audio et de la voix du navigateur).

- **Éléments audio** : créés et débloqués une fois dans le geste « Activer le son » (iOS refuse ensuite un
  élément neuf), puis réutilisés : deux pour la musique, quatre pour les bruitages.
- **Fondus (PA-3)** : 3 s en fondu croisé entre deux musiques, à partir du début réel de la lecture ; 3 s pour
  couper.
- **Ducking (PA-7)** : `mixer.voiceStart()` baisse la musique à 25 % (≈ −12 dB) avec une constante de 30 ms
  (95 % de la baisse en ≈ 90 ms, mesuré < 200 ms) ; `mixer.voiceEnd()` la remonte après 300 ms de maintien. C'est le
  point d'entrée générique « une voix commence / finit » : `useVoice` l'appelle pour le narrateur, les PNJ et les
  chuchotements ; toute nouvelle voix doit l'appeler aussi.
- **Panne** : bibliothèque indisponible, décodage refusé, pas de Web Audio : l'écran reste muet ou joue sans fondu
  ni ducking, et la partie continue.
- **Limite connue** : la voix reste un élément audio hors Web Audio ; sur iOS, où ce volume est en lecture seule, le
  curseur « voix » n'agit pas (le ducking de la musique, lui, fonctionne).

## Pas encore fait

- Lot 4 : style selon la direction artistique de l'univers, sources optionnelles. Le choix « première musique de
  l'ambiance » sera alors filtré par style.
- La musique de l'écran de présentation (`PresentationView`) garde son propre lecteur, hors mixeur.
