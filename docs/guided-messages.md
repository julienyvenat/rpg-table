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

## Hors lot 0

Musique d’attente et enchaînement attente → essai → relève → MJ humain (lot 1), image de remplacement et pause du tour
(lot 2), remplaçant de l’hôte (lot 3), « Signaler un problème » (lot 4, rpg-hub). L’interface reste en français : la
langue suit `table.lang`, et les textes anglais sont prêts pour le jour où la table changera de langue.
