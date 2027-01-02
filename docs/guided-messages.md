# Messages d’erreur guidés (CDC « Messages d’erreur guidés », lot 0)

Aucun écran de joueur ni d’hôte n’affiche un code d’erreur, une trace ou du jargon (ME-3). Un code (REST, trame `error`
du WebSocket, événement `agent.error`) passe toujours par le **catalogue** et devient un *cas* ; un code inconnu devient
`action_unavailable` (« Cette action n’a pas abouti. Réessaie dans un instant. »). Le détail technique reste côté serveur,
pour la page santé (ME-6, lots suivants).

## Catalogue

`frontend/src/guided/catalogue.json` : la source unique, lue par l’interface et par `tests/test_guided_messages.py`.

| Champ | Rôle |
|---|---|
| `register` | `universe` : petit souci passager (lenteur, nouvel essai, relève), message court dans l’univers, police de narration (ME-1). `clear` : vrai problème, dit ce qui se passe et quoi faire (ME-2). |
| `codes` | codes d’erreur rattachés à ce cas (un code n’appartient qu’à un cas). |
| `text` | `{fr, en}` : ce que voit le joueur (ME-4). |
| `host_text` | `{fr, en}`, facultatif : variante pour l’hôte quand il doit agir. |
| `actions` | boutons proposés à l’hôte (ME-5) : `retry` (Réessayer), `relief` (Passer à la relève), `human_gm` (Reprendre en MJ humain), `without_image` (Continuer sans l’image). |

Pour ajouter un cas : une entrée dans le JSON, FR et EN, sans chiffre, sans `_` ni mot technique (le test le vérifie).
Les refus des commandes de la console de l’hôte y sont aussi : il n’existe plus d’autre table code → texte.

Le catalogue tutoie, comme les exemples du CDC. Les écrans voisins vouvoient encore par endroits : ils passeront au
tutoiement quand ils seront retouchés.

## Affichage

- `GuidedMessage` (`frontend/src/components/GuidedMessage.tsx`) : registre `universe` en `role=status` et police Spectral
  (`.da-story`), registre `clear` en `role=alert`. Les boutons n’apparaissent que pour l’hôte, et seulement pour les
  actions que l’écran sait exécuter (`actions={{retry: …}}`) : jamais de bouton mort.
- `Notice` (joueur et MJ) : erreur courante, via `caseFor(code)`.
- `ConnectionLost` (joueur, MJ, TV) : « Ta connexion est coupée… » dès que la liaison en direct tombe alors que la
  table était affichée (moins d’une seconde) ; il disparaît à la reconnexion automatique.
- Console de l’hôte : quand le dernier événement du MJ IA est un `agent.error`, ou que le MJ IA tarde au-delà du délai
  (voir « MJ IA muet » ci-dessous), cas `gm_silent` avec « Réessayer », « Passer à la relève » et « Reprendre en MJ
  humain ». Depuis YVE-554, ce message et ses boutons sont sur l’écran de l’hôte (carte « Alertes du MJ IA »), la console
  complète étant dans ☰ Outils.
- Fil de la partie : `agent.error`, `action.failed` et `agent.media.failed` affichent le texte du catalogue, jamais
  celui de l’événement.

## Ton de l’univers (ME-7)

`browser-context` peut porter `guided_tone` : `{"<cas>": {"fr": "…", "en": "…"}}`. Seuls les cas du registre
`universe` le suivent (200 caractères au plus) ; les messages clairs gardent toujours le texte du catalogue. Le serveur
ne remplit pas encore ce champ : il viendra de la fiche de direction artistique de l’univers (partie voix).

## MJ IA muet : attente, essai, relève, MJ humain (lot 1, ME-5, ME-11)

gm-agents surveille chaque appel de modèle pendant un tour (rpg-gm-agents `docs/member-providers.md`) : après 10 s il
émet `provider.waiting`, après 25 s sans réponse il abandonne l’appel et fait **un nouvel essai** (`provider.retrying`),
puis passe à la **relève** du fournisseur (annoncée par `ai.provider_relief`), puis au **MJ humain** quand plus personne
ne peut prendre la relève (FIP-19). La table reçoit ces trames comme `agent.provider.waiting` et
`agent.provider.retrying`, publiques et **vides** (le serveur retire toute donnée pour les joueurs).

| Étape (flux en direct, depuis `action.running`) | Cas | Écrans |
|---|---|---|
| `agent.provider.waiting` | `gm_waiting` « Le narrateur reprend son souffle… » | joueur, TV, console de l’hôte |
| `agent.provider.retrying` | `gm_retrying` « Le narrateur cherche ses mots… » | idem |
| `ai.provider_relief` vers une clé | `gm_relief` « Une autre voix reprend le fil du récit. » | idem |
| un tour qui tarde depuis plus de 45 s (`CLEAR_AFTER_MS`, comptées depuis le premier signal du tour), tour fini en `agent.error`, ou coupé par le délai d’un tour (`action.cancelled` sans demande) | `gm_silent`, message clair | joueur et TV : message seul ; hôte : message et boutons |

Chat vocal (CV-13, `components/VoiceChat.tsx`) : `voice_weak` (connexion trop faible) et `voice_lost` (connexion coupée),
registre clair, au joueur dont la connexion tombe, avec « Reconnecter le chat vocal » ; voir `docs/voice-chat.md`.

Tout s’efface à la narration ou à la fin du tour (`guided/gmSilence.ts`, composant `GmSilence`). Le registre dans
l’univers garde la musique de la scène, qui continue de jouer pendant l’attente (textes d’attente préparés, PS-10) : la
musique d’attente est celle que la préparation du scénario a prévue.

Boutons de l’hôte (`GuidedMessage` dans la console ; tout MJ humain de la campagne, donc aussi le MJ humain qui mène la
narration) :

- **Réessayer** : `POST console/ai/retry {operation_id}`. Le dernier tour de joueur, échoué ou encore en cours, est
  rejoué tel quel (même joueur, même personnage, même texte), sous une nouvelle opération ; un tour en cours est d’abord
  annulé, et un tour coupé par le délai de la table se relance aussi. La copie garde la place de l’original dans la file.
  Refus clairs (409) : `nothing_to_retry` sans tour à relancer, `ai_gm_suspended` si le MJ IA est suspendu,
  `retry_after_effects` si le tour a déjà appliqué un effet (le rejouer l’appliquerait deux fois : l’hôte le termine en
  MJ humain), `retry_too_late` si le jeton du joueur expire dans moins d’une minute (le joueur refait son action).
  Quand la copie part, ces refus sont revérifiés contre l’original terminé, avec en plus `retry_already_answered` s’il
  s’est terminé normalement après le clic (le joueur a déjà sa narration). Le joueur lit alors la version joueur du
  message (`text`), l’hôte la sienne (`host_text`).
- **Passer à la relève** : `POST console/ai/relieve {operation_id}`. gm-agents relève tout de suite le fournisseur de la
  partie (`POST /sessions/{id}/provider-relief`, raison `host` au journal), puis le tour est rejoué avec le suivant
  (sauf dans les deux derniers cas ci-dessus). Plus de relève : gm-agents a passé la main à l’hôte (`outcome: human`),
  le tour en cours est arrêté et rien n’est rejoué. 409 `relief_unavailable`
  pour une partie sans chaîne de fournisseurs (fournisseur du serveur).
- **Reprendre en MJ humain** : `POST console/ai/take-over`, inchangé (H-5).

Ces commandes sont idempotentes (reçu par opération), refusées aux joueurs, à la TV et au MJ IA (403), et entrent au
journal de la console (`console.retried`, `console.relieved`). Le tour relancé garde l’identifiant de la requête de
l’hôte pour la page santé (ME-6). Quand le Claude d’un membre mène, sa propre vigie de relève s’applique (CM-21) : ces
boutons ne s’affichent pas.

## Remplaçant de l'hôte (lot 3, ME-15, ME-16)

L'hôte se déconnecte : la partie continue, et ses boutons passent à un remplaçant. La table le choisit à chaque
changement de présence (`realtime.stand_in`) :

1. personne tant qu'un MJ humain de la campagne est connecté ;
2. sinon le remplaçant que l'hôte a désigné au salon du hub (`host.substitute_id` du contexte de séance, rpg-hub
   `docs/sessions.md`), s'il est connecté ;
3. sinon le premier joueur arrivé parmi ceux qui sont connectés (un joueur qui se reconnecte arrive après les autres).

`presence.updated` porte `stand_in` (sujet ou `null`) : tous les écrans affichent `host_away` (le remplaçant lit sa
variante « tu tiens ses boutons »), et le remplaçant reçoit, quand le MJ IA ne répond plus, les boutons « Réessayer »
et « Passer à la relève ». Ils disparaissent dès que l'hôte revient (`stand_in: null`). Côté serveur, le remplaçant du
moment peut seulement :

- `POST /prepare` : rejoue la préparation **de l'hôte mémorisé** (jamais à son nom à lui), et seulement si l'hôte
  l'a déjà demandée ;
- `POST console/relief/announce` : annonce le MJ suivant de l'ordre de relève fixé par l'hôte.

Il n'a ni la console (vue omnisciente, journal), ni les autres commandes : « Reprendre en MJ humain » et les boutons
de l'image en attente (« Réessayer », « Continuer sans l'image », lot 2) restent réservés à un MJ de la campagne.

## « Signaler un problème » (lot 4, ME-8 à ME-10)

Un bouton dans la barre de l'écran du joueur, de celui du MJ et de la console de l'hôte (la TV n'en a pas). Phrase
facultative (1 000 caractères au plus) ; l'écran envoie `POST /api/v1/sessions/{id}/reports`
`{screen: player|gm|host, text, request_id?}` avec l'identifiant de sa dernière requête en échec. La table vérifie que
le compte est membre de la partie, puis transmet au hub (`POST /api/v1/reports`, jeton de service `hub:append`) avec le
joueur et la partie ; le hub ajoute l'heure. Réponse 202, et l'écran affiche « Merci, c'est transmis. » (`report_sent`),
sans promettre de réponse. Le signalement n'apparaît que dans la page santé du hub, reliée aux journaux du moment
(rpg-hub `docs/health.md`) ; aucun événement de la table ne le diffuse.

**Capteur de bugs (v1.1, ME-17 à ME-20).** En ouvrant le formulaire, l'écran prend une capture de la page telle que la
personne la voit (`html-to-image`, JPEG d'environ 2 millions de pixels au plus), la montre et la joint sauf si la case
« Joindre une capture de mon écran » est décochée. Il envoie aussi `state` = `{viewport: {width, height, ratio}, browser,
errors, events}` (`frontend/src/bugReport.ts`) : les 20 dernières erreurs (statut, code et identifiant de requête des
appels en échec, trames `error` du WebSocket, erreurs JavaScript) et les 30 derniers événements de la partie, **leur type
seul**, jamais leur contenu. La table refuse tout autre champ (422), ajoute sa version (`RPG_VERSION`) et transmet ; le
hub vérifie la capture (`data:image/png|jpeg|webp;base64,`, signature du type, 2 Mo au plus), repasse l'état au filet
anti-secrets et rend un numéro : la réponse devient `{status: 'sent', number}` et l'écran affiche « Signalement n° 42 ».
Une capture de joueur ne montre que sa page, qui ne reçoit que ce que voit son personnage ; celle d'un écran de MJ peut
montrer des secrets : comme tout signalement, seule la session navigateur de l'admin l'ouvre.

## Lot 2 : images et voix, reconnexion, pause du tour (ME-12 à ME-14)

**Image en échec.** Le MJ peut diffuser une image de scène par son job rpg-media, fini ou non (`POST /media` avec
`job_ref` sans `asset_ref`, voir [media](media.md#image-de-scène-en-attente-messages-guidés-lot-2)). Les écrans
affichent tout de suite le visuel de remplacement de la charte (`SceneImage` : hexagone or, cas `image_pending` dans
l'univers) ; la table suit le job, le fait regénérer par rpg-media s'il échoue, et la vraie image remplace le visuel dès
qu'elle est prête. L'hôte a « Réessayer » et « Continuer sans l'image ». Un fichier d'image momentanément indisponible
(rpg-media injoignable) affiche le même visuel, et l'écran le relit seul (2, 4, 8, 15 puis 30 s) jusqu'à ce qu'il
revienne. Une voix en échec laisse le texte : voix du narrateur, puis voix du navigateur, puis texte seul, sans message.

**Reconnexion.** Le message `connection_lost` s'affiche en moins d'une seconde ; chaque nouvel essai part en moins de
3 secondes (délai plafonné à 2,5 s), et tout de suite quand le navigateur retrouve le réseau (`online`). La reprise
(`resume` avec `after_seq`) rend l'état et les événements manqués : le joueur retrouve tout là où il en était.

**Pause du tour.** En combat, si le personnage actif est celui d'un joueur qui n'a plus aucune connexion (plus de
3 secondes), la table annonce `turn.paused` `{token_id, seconds, remaining}` à tous les écrans (`TurnPause` : cas
`turn_paused`, texte d'hôte pour le MJ, temps restant). S'il revient, `turn.resumed` (`reason: back`) ; si le MJ change
le tour, `reason: changed`. Au bout du délai, la table passe le tour elle-même (changement d'état
`combat.turn_passed`, au nom de `service/table`, puis fin et début de tour des règles et des zones au nom d'un hôte
connecté) et annonce `turn.resumed` `reason: passed`. Le délai vaut 60 s ; seul l'hôte le règle
(`PATCH console/settings` `turn_pause_seconds`, 10 à 600, voir [console](host-console.md)). Les créatures du MJ, les
jetons cachés et les personnages sans joueur ne sont jamais mis en pause. La pause vit en mémoire : après un
redémarrage, la première présence ou le premier changement d'état la relance avec un délai complet.

## Langue

L’interface reste en français : la
langue suit `table.lang`, et les textes anglais sont prêts pour le jour où la table changera de langue.
