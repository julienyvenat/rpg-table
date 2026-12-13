# Pupitre d'ambiance — lecteur, fondus, curseurs, ducking et pupitre du MJ

CDC « Pupitre d'ambiance » v1.0, lots 1 et 3 (PA-1, PA-3, PA-5 à PA-9, PA-13). Code : `rpg_table/ambiance.py`,
`frontend/src/audio/mixer.ts`, `frontend/src/hooks/useAmbiance.ts`, `frontend/src/components/Ambiance.tsx`. Tests :
`tests/test_ambiance.py` (vrai hub, rpg-media simulé), `tests/test_ambiance_browser.py` (Chromium). Source musicale :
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

**Automatique par défaut (PA-1).** Tout changement de mode (MJ, MJ IA, console de l'hôte, combat) met l'ambiance du
mode, sans piste ni choix manuel. Une ambiance verrouillée ne bouge plus jusqu'à sa libération (PA-9).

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
en WebSocket). Le **MJ IA** (jeton de service) ne choisit que `ambiance` ou `track`, jamais une ambiance verrouillée
(409 `ambiance_locked`), et ne relance jamais une musique coupée ; verrou, musique et curseurs de la TV lui renvoient
403 `human_gm_required`. Le
**pupitre** (PA-8) est réservé au MJ humain, hôte compris (PA-6 : « le MJ ou l'hôte règle les curseurs de la TV »).

## Ce que joue un écran

Musique, par priorité : la piste choisie au pupitre ; sinon, hors choix manuel du MJ, l'ambiance publiée en
exploration ou la musique préparée de la scène (PA-2) ; sinon la **première musique de la bibliothèque** pour
l'ambiance (même choix sur tous les écrans). `music: stopped` coupe en fondu. Le crédit de la piste (CC BY) s'affiche.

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

- Lot 2 : le MJ IA choisit l'ambiance selon la scène et ne fait que suggérer quand un MJ humain est présent ; il
  utilisera `POST …/ambiance/audio` (aucun outil MCP de la table n'est ajouté ici).
- Lot 4 : style selon la direction artistique de l'univers, sources optionnelles. Le choix « première musique de
  l'ambiance » sera alors filtré par style.
- La musique de l'écran de présentation (`PresentationView`) garde son propre lecteur, hors mixeur.
