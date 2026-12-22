# Pupitre d'ambiance — lecteur, fondus, curseurs, ducking, pupitre du MJ, style et sources

CDC « Pupitre d'ambiance » v1.0, lots 1 à 4 (PA-1 à PA-13) et §5.3 (bruitages des coups). Code : `rpg_table/ambiance.py`, `rpg_table/music_assistant.py`,
`frontend/src/audio/mixer.ts`, `frontend/src/hooks/useAmbiance.ts`, `frontend/src/components/Ambiance.tsx`. Tests :
`tests/test_ambiance.py`, `tests/test_ambiance_auto.py` et `tests/test_ambiance_source.py` (vrai hub, rpg-media, codex et Music
Assistant simulés), `tests/test_ambiance_browser.py` (Chromium). Source musicale :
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
| `style` | style musical de l'univers (lot 4), vocabulaire de la bibliothèque (`medieval`, `celtique`, `epique`, `sombre`) ; `null` : `default_style` de la bibliothèque |
| `source` | source musicale choisie par l'hôte (lot 4) : `library` (par défaut) ou `music_assistant` |
| `player` | enceinte Music Assistant de la pièce de l'hôte (`player_id`), sinon `null` |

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
| `GET /api/v1/sessions/{id}/ambiance/source?view=` | — | membre, TV | `{source, status}` : source de la partie et son état (`ok`, `unavailable`, ou `pending` tant que la table ne sait pas encore si l'enceinte répond) ; la TV le relit à chaque (re)connexion, puis suit l'événement éphémère `ambiance.source` |
| `GET /api/v1/sessions/{id}/ambiance/sources` | — | MJ humain (l'hôte) | sources proposées (`library`, et `music_assistant` si le déploiement l'a configuré, avec `available`) et lecteurs de Music Assistant `{id, name, available}` |
| `GET /api/v1/sessions/{id}/ambiance/tracks/{slug}?view=` | — | membre, TV | MP3 de la piste, relayé en flux avec l'identité de service de la table (`media:read`) ; l'en-tête `Range` est transmis (206), Safari et iOS lisent l'audio par plages |
| `GET /api/v1/sessions/{id}/ambiance/universe-music` | — | MJ humain | morceaux de la bibliothèque musicale de l'univers (rpg-codex) : `{id: music/…, title, status: kept\|to_review, duration_seconds, …}` ; voir « Musique de l'univers » |
| `GET /api/v1/sessions/{id}/ambiance/universe-music/{id}?view=` | — | MJ ; membre, TV et observateur pour le morceau en cours | WAV du morceau, relayé depuis le codex ; `Range` servi par la table (206) |

`track` doit être une musique de la bibliothèque (422 sinon ; acceptée sans contrôle si rpg-media est absent), ou un
morceau gardé ou « à écouter » de l'univers (`music/<12 hex>`, 422 sinon, 503 si le codex ne répond pas).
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
musique de la bibliothèque** pour l'ambiance dans le style `style`, sinon dans le `default_style` de la bibliothèque,
sinon la première de l'ambiance (même choix sur tous les écrans, `pickMusic` et `pick_music`). Un combat remplace donc la musique de la
scène par celle du combat, en fondu. Juste après un lancement, l'état arrive souvent avant la scène diffusée : l'écran
attend celle-ci (même `scene_id`) pour n'enchaîner qu'un fondu, vers la musique préparée. `music: stopped` coupe en fondu. Le crédit de la piste (CC BY) s'affiche.

- **TV** : joue après « Activer le son » ; ses curseurs sont ceux de `state.ambiance.tv`.
- **Joueur à distance** : case « Ambiance sur cet appareil » et trois curseurs gardés dans le navigateur
  (`localStorage`) ; ils ne sont jamais envoyés au serveur et n'agissent pas sur la TV. Après un rechargement, le
  navigateur exige un nouveau geste : l'écran affiche « ▶ Activer le son ».
- **Tablette du MJ** : pupitre seulement, aucun son (la TV l'entend).

## Bruitages des coups (§5.3)

« Le MJ passe en combat : la musique de combat prend le relais en fondu ; les coups ont leurs bruitages. » La TV et
l'écran d'un joueur à distance qui a activé le son jouent, à chaque coup résolu, **un** bruitage court de la
bibliothèque libre, par `mixer.playSfx` sur le bus « bruitages » (curseur PA-5 : celui de la TV, ou celui de
l'appareil). La tablette du MJ n'en joue pas (la TV l'entend).

- **Coup de la table** (MJ humain, joueur, moteur de règles) : `fx.played`, l'effet visuel du coup. Il est déjà filtré
  pour chaque écran ([effets visuels](visual-effects.md), EV-11 à EV-13) : rien d'un jet caché ni d'une résolution
  secrète du MJ, rien sur une créature que l'écran ne voit pas. Un plan vide ne joue rien.
- **Coup du MJ IA** : `agent.effect.applied` (`damage`, `heal`, `condition_add`, `condition_remove`), seulement sur
  un jeton que l'écran voit, comme la bulle de l'effet sur la carte ; le MJ IA applique ses effets sans passer par la
  résolution de la table.
- **Famille** : la plus parlante du plan gagne (`coupOf` dans `useAmbiance.ts`) : `critical` (coup critique), `miss`
  (coup manqué), `hit` (impact, mort), `heal` (soin), `burst` (explosion de zone), `spell` (projectile, rayon, aura,
  état). La bibliothèque classe ses bruitages par famille (`cues`, docs/library.md de rpg-media) ; l'écran prend celui
  du style de l'univers (`style`), sinon du style par défaut, sinon le premier (`pickCoup`). Sans explosion, le sort ;
  sans critique, le coup porté.
- **Une fois, en direct** (`useFreshEvents`) : jamais à la reconnexion (`fx.played` est éphémère, et l'historique
  rejoué ne relance rien), jamais au « Rejouer le dernier effet » du MJ (`replay: true` : l'image seulement).
- **Après les dés** (EV-6) : chez un joueur, le bruitage attend que le plateau de dés ait montré ses résultats
  (15 s au plus), comme l'effet visuel ; la TV n'a pas de plateau.
- Effets visuels de combat coupés par le MJ pour la séance (EV-7) : la table n'envoie plus `fx.played`, les coups de
  la table n'ont donc plus de bruitage ; le curseur « bruitages » à 0 les coupe sans couper les animations.

Les sons synthétisés de l'écran (`playCue`, case « Bruitages (dés, combat) » du menu Effets, [game-feel](game-feel.md))
restent pour les dés et l'interface ; avec le son d'ambiance, ils passent par le même bus « bruitages », et le coup ou
le soin leur est retiré : un seul son par coup.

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

## Style de l'univers (lot 4, PA-4)

Le style musical suit la partie « son » de la fiche de direction artistique de l'univers (CDC « Direction artistique
par univers »). Cette fiche n'existe pas encore (YVE-250, en attente) : `style` reste `null` et la bibliothèque joue son
`default_style` (`medieval`). Chaque style de la bibliothèque a une musique en narration, en exploration et en combat
(`docs/library.md` de rpg-media).

**Point d'accroche** : quand rpg-codex exposera la partie « son » de la fiche, la table posera son style dans
`state.ambiance.style` au démarrage de la partie (une écriture `ambiance.style`, comme `follow_scene`), et à chaque
modification de la fiche. Écrans et Music Assistant en tiennent déjà compte ; rien d'autre ne change.

## Source musicale de la partie (lot 4, PA-10 à PA-13)

L'hôte (MJ humain de la partie) choisit la source au pupitre (« Source musicale »). Un joueur, la TV et le MJ IA ne la
changent pas (403, `human_gm_required` pour le MJ IA).

- **Bibliothèque libre** (par défaut, PA-10, PA-13) : sans l'infrastructure de Julien et sans Deezer, la partie a du
  son.
- **Deezer** (PA-11) : pas une source. La vérification du lot 0 est défavorable (extraits de 30 s, plus de nouvelle
  application, `docs/verification-sources.md` de rpg-media) ; `source: deezer` est refusé (422).
- **Music Assistant** (PA-12), option de déploiement : `TABLE_MUSIC_ASSISTANT_URL` (`http(s)://hôte[:port]`, souvent
  en http sur le réseau local de l'hôte) et `TABLE_MUSIC_ASSISTANT_TOKEN_FILE` (fichier mode 600 du jeton, jamais dans
  un journal, relu à chaque appel : absent, vide ou lisible par d'autres, l'option est seulement indisponible). Sans
  eux, l'option n'est pas proposée (`source_unavailable`, 422). L'hôte choisit une enceinte
  (`player` ; sans enceinte : `player_required`, 422).

Avec Music Assistant, la table lui envoie en tâche de fond, à chaque changement d'état qui touche la musique, par son
API HTTP (`POST /api`, jeton Bearer, 3 s au plus) : `players/cmd/volume_set` (curseur musique de la TV),
`player_queues/play_media` avec l'adresse publique d'origine de la piste (`source_url` de la bibliothèque, licence
libre vérifiée) puis `player_queues/repeat` (`one` : la piste boucle, comme sur la TV), ou `players/cmd/stop`
(musique coupée, autre enceinte choisie pour l'ancienne, retour à la bibliothèque). Une commande identique à la
précédente n'est pas renvoyée. Un seul envoi à la fois par partie, avec le dernier état : une panne lente n'empile
rien. La TV se tait tant que l'état est `ok`, garde bruitages et voix, et affiche le crédit
de la piste jouée sur l'enceinte ; les joueurs à distance gardent leur lecteur.

**Repli** : Music Assistant injoignable, en erreur, ou rien à lui faire jouer (piste sans adresse publique) → `ambiance.source {status: unavailable}` : la
TV rejoue la bibliothèque, la partie continue. La table réessaie au changement suivant (et à l'ouverture de la TV après
un redémarrage). Retour à `ok` : la TV se retire en fondu.

**Limites** (vérification du lot 0) : l'enceinte suit l'ambiance sans les fondus ni le ducking de la plateforme (le
délai d'une commande réseau n'est pas garanti sous 200 ms) ; la musique préparée d'une scène et l'ambiance publiée en
exploration n'ont pas d'adresse publique : l'enceinte joue la musique de la bibliothèque pour leur ton. Une source
propre à l'hôte (son abonnement) n'est pas proposée : droits non vérifiés par la plateforme.

## Musique de l'univers (CDC « Musique générée en local », lots 2 et 5 : MG-4, MG-10, MG-14)

La musique générée **complète** la bibliothèque libre sans la remplacer (MG-1). Le pupitre du MJ humain propose, dans la
liste « Piste », un groupe « Musique de l'univers » à côté de la « Bibliothèque libre » : les morceaux de la bibliothèque
musicale de l'univers (rpg-codex, `docs/music.md`), gardés ou « à écouter » (morceau généré pas encore validé dans le
Studio, jouable quand même, MG-10). Un morceau **rejeté n'est jamais proposé** : le codex ne le liste ni ne le relaie, et
la table refuse de le jouer (422).

- Choisi, il devient la piste (`track: music/<12 hex>`) : la TV et les joueurs à distance le jouent en boucle comme une
  piste de la bibliothèque (fondus, ducking). Crédit affiché : « Musique de l'univers (générée…, licence MIT) », sans
  titre ni description.
- **Revue de fuite** : la liste (titres, descriptions, scènes d'origine) reste au MJ. Un joueur, la TV ou un observateur
  n'obtient que le fichier du **morceau en cours** (404 pour tout autre morceau, ou quand la musique est coupée) ; l'id
  du morceau dans l'état ne dit rien de son contenu.
- Le fichier (WAV de 20 Mo au plus) est relu au codex, gardé en mémoire une minute pour les deux derniers morceaux (un
  morceau rejeté entre-temps est alors refusé par le codex), et servi par
  plages (`Range`) pour Safari et iOS. Music Assistant ne le joue pas (pas d'adresse publique) : la TV le reprend.
- Musique préparée d'une scène : le relais `scenes/files/…` accepte désormais un fichier audio jusqu'à 21 Mio (boucle
  générée placée dans la scène par la préparation, lot 3), sans le garder en mémoire au-delà de 8 Mio.

- **Chansons du monde du jeu** (lot 5, MG-12 à MG-14) : une chanson porte `song` (`lang`, `lyrics`) dans la liste du MJ
  et « · chanson (FR) » dans le pupitre. Elle n'est **ni proposée ni jouable** (422) si l'un de ses thèmes est sur la
  ligne d'un joueur de la campagne ou retiré du scénario (mêmes lignes que les tables aléatoires,
  `RandomTables.lines`), y compris une ligne posée après que le créateur l'a gardée : la liste est relue à chaque
  ouverture du pupitre. Limites illisibles : aucune chanson proposée, les morceaux instrumentaux restent. Les thèmes
  ne sortent jamais de la table. Une chanson en cours de lecture quand une ligne est posée n'est plus relayée (404),
  au plus 30 s plus tard : le relais audio relit les morceaux proposés de la campagne toutes les 30 s.

Tests : `tests/test_ambiance_universe.py` (vrai hub, codex simulé), `tests/test_ambiance_browser.py`
(`test_the_console_offers_the_universe_music_and_the_tv_plays_it`).

## Pas encore fait

- Lecture de la partie « son » de la fiche de direction artistique (après YVE-250) : point d'accroche ci-dessus.
- La musique de l'écran de présentation (`PresentationView`) garde son propre lecteur, hors mixeur.
