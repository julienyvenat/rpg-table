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
- Console de l’hôte : quand le dernier événement du MJ IA est un `agent.error`, cas `gm_silent` avec « Réessayer »
  (relance la préparation) et « Reprendre en MJ humain ». « Passer à la relève » se branche au lot 1.
- Fil de la partie : `agent.error`, `action.failed` et `agent.media.failed` affichent le texte du catalogue, jamais
  celui de l’événement.

## Ton de l’univers (ME-7)

`browser-context` peut porter `guided_tone` : `{"<cas>": {"fr": "…", "en": "…"}}`. Seuls les cas du registre
`universe` le suivent (200 caractères au plus) ; les messages clairs gardent toujours le texte du catalogue. Le serveur
ne remplit pas encore ce champ : il viendra de la fiche de direction artistique de l’univers (partie voix).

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

Il n'a ni la console (vue omnisciente, journal), ni les autres commandes : « Reprendre en MJ humain » reste réservé à
un MJ de la campagne, et « Continuer sans l'image » viendra avec le lot 2.

## « Signaler un problème » (lot 4, ME-8 à ME-10)

Un bouton dans la barre de l'écran du joueur, de celui du MJ et de la console de l'hôte (la TV n'en a pas). Phrase
facultative (1 000 caractères au plus) ; l'écran envoie `POST /api/v1/sessions/{id}/reports`
`{screen: player|gm|host, text, request_id?}` avec l'identifiant de sa dernière requête en échec. La table vérifie que
le compte est membre de la partie, puis transmet au hub (`POST /api/v1/reports`, jeton de service `hub:append`) avec le
joueur et la partie ; le hub ajoute l'heure. Réponse 202, et l'écran affiche « Merci, c'est transmis. » (`report_sent`),
sans promettre de réponse. Le signalement n'apparaît que dans la page santé du hub, reliée aux journaux du moment
(rpg-hub `docs/health.md`) ; aucun événement de la table ne le diffuse.

## Hors lots 0, 3 et 4

Musique d’attente et enchaînement attente → essai → relève → MJ humain (lot 1), image de remplacement et pause du tour
(lot 2). L’interface reste en français : la
langue suit `table.lang`, et les textes anglais sont prêts pour le jour où la table changera de langue.
