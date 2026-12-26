# Voix, messages privés et console de l'hôte — lot 5

Source : CDC JDR 4.0 du 23/11/2026, §5.6, §6 et §12.2.

## Voix du MJ (VOX-1 à VOX-5, TV-N2, COM-1)

Le texte s'affiche tout de suite sur tous les écrans, par les événements habituels. La voix
suit ensuite, phrase par phrase (VOX-3).

La table découpe chaque réplique en phrases : 600 caractères au plus par phrase, 64 phrases
au plus. Elle demande chaque phrase à rpg-media (`POST /api/v1/speech/live`, Piper par défaut)
avec son identité de service et le scope `media:generate`. Le navigateur précharge la phrase
suivante pendant que la phrase courante joue.

Si rpg-media est absent, en erreur ou trop lent, la table renvoie 503 `voice_unavailable`.
Le navigateur lit alors la phrase avec sa propre voix (`speechSynthesis`, VOX-2) et continue
ainsi jusqu'à la fin de la réplique. Les délais : `TABLE_VOICE_TIMEOUT` (6 s) côté table,
5 s côté navigateur.

| Route (cookie ou bearer `table:read`) | Rôle |
|---|---|
| `GET /api/v1/sessions/{id}/voice/{event_id}?view=tv\|default` | `{event_id, audience, sentences}` |
| `GET /api/v1/sessions/{id}/voice/{event_id}/{index}?view=…&lang=fr` | audio WAV ou MP3 de la phrase (`no-store`) ; exige `X-Voice-Consent: true` |
| `PUT /api/v1/sessions/{id}/private-audio` `{enabled}` | le joueur déclare son audio privé (COM-5) |
| `GET /api/v1/sessions/{id}/private-audio` | MJ seulement : sujets qui ont un audio privé |

**Routage décidé par le serveur à chaque requête (VOX-4, COM-4)**

| Réplique | Où elle est lue |
|---|---|
| Narration officielle publique, narration du MJ IA, chat public d'un MJ | TV seulement (`view=tv`) ; sur un téléphone : 403 `public_voice_on_tv` |
| Message privé du MJ (humain ou IA) à un joueur | appareil de ce joueur seulement, hors TV, s'il a déclaré un audio privé ; sinon 403 `private_audio_required` et texte seul |
| Message d'un joueur (public ou privé au MJ), événement inconnu | jamais lu : 404 |

- Un autre joueur, la TV ou la tablette du MJ reçoivent un 404 pour un message privé : ils ne
  peuvent même pas en lister les phrases.
- L'audio en cache (128 phrases, mémoire) repasse par les mêmes contrôles.
- Les droits sont revérifiés après la synthèse.

**Consentements.** La voix exige `voice_enabled` dans la session du hub (case « Activer la voix »
du MJ dans le lobby). Sinon, la table renvoie 409 `voice_disabled` et aucun appareil ne lit
rien, pas même avec la voix du navigateur. Le consentement local s'ajoute à celui du hub :
- sur la TV, le bouton « Activer le son et la voix » ;
- sur le téléphone, la déclaration « audio privé ».

Les répliques reçues avant ce consentement ne sont jamais rattrapées, et une reconnexion ne relit
pas l'historique.

La déclaration d'audio privé est gardée en mémoire par la table. Le navigateur la renvoie à
chaque connexion (stockage local par session), donc un redémarrage de la table ne la perd pas
longtemps.

## Messages privés (COM-1 à COM-6)

- **MJ humain** : action rapide « 🔒 Message privé » de la tablette, ou destinataire du fil.
  Chaque joueur y est indiqué « 🎧 lu à l'oreille » ou « texte seul ».
- **MJ IA** : outil MCP `send_private_message(session_id, operation_id, to, text)`.
  - `to` est la référence `characters:character/<uuid>` du personnage, ou le sujet du joueur.
    La table résout le propriétaire courant à partir du hub.
  - L'identité de service gm-agents doit être MJ de la campagne avec `table:write`.
  - Le MJ IA ne peut pas écrire en public par le chat : sa narration publique passe par ses tours.
- **Réponse du joueur (COM-6)** : bouton « Répondre en privé » sur le message reçu, ou case
  « Au MJ seulement ». Le MJ IA relit ces réponses avec `list_private_messages(session_id,
  after_seq)`, qui correspond à `GET /private-messages` (MJ seulement). Avec un MJ IA, le joueur peut aussi
  le dire en maintenant « 🔒 Parler au MJ » du chat vocal : la table le fait retranscrire et l'enregistre comme ce même
  message privé, marqué `spoken: true` (« 🎙️ dit à la voix », voir [chat vocal](voice-chat.md), lot 3).
- **Repère visuel (COM-3)** : violet, cadenas et « Visible par toi seul ». Hors de l'onglet Récit,
  un bandeau violet signale un nouveau message privé.
- **Confidentialité côté serveur** : projection lot 1 inchangée. Un message privé ne part qu'à
  son auteur, à son destinataire et aux MJ, jamais aux autres joueurs ni à la TV : direct, rejeu,
  `/events`. Le journal du hub le garde en visibilité `gm`.

## Console de l'hôte (H-1 à H-3)

Dans une partie avec MJ IA, la personne qui a le rôle MJ dans le hub est l'hôte : elle a créé la
partie et relié le MJ IA. Sa tablette affiche alors la console de l'hôte (H-1) : la vue MJ
omnisciente en lecture seule (H-2), soit le scénario, les éléments cachés, la carte complète,
les PNJ et le fil. Les outils d'édition sont retirés : notes, brouillard, pions, médias, dés,
chuchotements, saisie dans le fil.

Actions (H-3) :
- **Forcer un mode** : `mode.set`, dans les mêmes conditions que pour le MJ ; le MJ IA garde la main
  ensuite.
- **« Réessayer le lancement de la partie »** : rappelle le point idempotent « prépare-toi »
  (`POST /prepare`, OT-2/OT-4), puis relit l'état.

La console affiche aussi « Table prête », « MJ IA branché » et les derniers blocages
(`agent.error`, `action.failed`). Elle est réservée côté serveur : les joueurs n'ont jamais la
projection MJ, et seul le MJ courant peut forcer un mode ou relancer la liaison.

La lecture seule est une limite d'interface. Les droits du hub restent ceux d'un MJ, comme
au lot 1. Journal, commandes, relève et réglages de la v1.2 (H-4 à H-7) : voir
[host-console.md](host-console.md).

## Vérification

- `tests/test_voice_private.py` (vrai hub, JWT réels) :
  - routage public (TV) et privé (destinataire avec audio privé) ;
  - 404 pour les autres joueurs, la TV et le MJ ;
  - consentements : hub `voice_enabled` et `X-Voice-Consent` ;
  - 503 de rpg-media, qui déclenche la voix du navigateur ;
  - contrat HTTP table → media (`media:generate`, une phrase, audio seulement) ;
  - message privé du MJ IA par MCP avec son vrai jeton de service : par personnage, idempotent,
    absent chez les autres joueurs et sur la TV ;
  - réponse du joueur relue par `list_private_messages`.
- `tests/test_voice_browser.py` (Chromium, API et WebSocket scriptés) :
  - TV : Piper pour la phrase disponible, voix du navigateur pour la phrase en échec ;
  - rpg-media injoignable : toute la réplique en voix du navigateur ;
  - silence si la voix est coupée au hub ;
  - téléphone : déclaration d'audio privé, bandeau et lecture du seul message privé, réponse
    privée, texte seul après retrait ;
  - console de l'hôte en lecture seule : « Réessayer » et mode forcé.
- Captures dans `docs/proofs/lot5/` (`TABLE_SCREENSHOTS=<dossier>`). Sans police emoji, le
  bac à sable affiche le cadenas et le casque comme des carrés ; les appareils réels les affichent.

**Déploiement** : ajouter `media:generate` à l'audience `rpg-media` dans la délégation de
service `table` du hub (`register-service-client table --grants`).
