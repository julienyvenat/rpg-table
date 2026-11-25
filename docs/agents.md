# MJ IA : actions et reprise

Le MJ initialise explicitement le pont avec `POST /api/v1/sessions/{uuid}/agent-session`,
corps `{operation_id, lang?}`. La table transmet le contexte hub et le roster réel ;
aucun joueur ne peut créer la session distante sous son identité. `GET` sur la même
route retourne uniquement les identifiants de liaison et son statut.

Le joueur propriétaire d'un personnage actif envoie `POST /actions` avec
`{operation_id, character_ref, text, lang?}`. Réponse202 : `action_id` (`action/UUID`),
statut et informations de suivi. Le nom de l'acteur vient de rpg-characters.
Les champs d'identité, mode, URLs et résultats déclarés par le client sont refusés.
Le mode MJ humain refuse cette voie ; ses consultations sont distinctes.

Les routes de ce document sont relatives à `/api/v1/sessions/{uuid}`.

| Route | Accès / résultat |
|---|---|
| `GET /actions?limit=50&offset=0` | Membre actuel ; filtre de visibilité avant pagination |
| `GET /actions/{uuid}` | Statut persistant, sans jeton ni état de fiche privé |
| `DELETE /actions/{uuid}` | `{operation_id}` ; auteur actuel ou MJ, intention d'annulation persistante |
| `POST /actions/{uuid}/reconcile` | Auteur actuel ou MJ ; récupère un résultat distant incertain |
| `GET /agent-session/roster` | MJ actuel ; roster lié et révision distante |
| `POST /agent-session/roster` | MJ actuel ; `{operation_id, expected_roster_revision}` ; synchronisation explicite via gm-agents18 |

Les commandes WS `action.submit` et `action.cancel` utilisent ces mêmes autorités.
`action.cancel` ajoute `action_id` au corps d'annulation. Le backend Bearer ne
reçoit aucun Origin de navigateur ; le SSO navigateur relève du ticket10.

## Exécution et reçus

Une file FIFO persistante par séance accepte20 actions en attente, dont2 par
sujet. Un seul tour s'exécute par séance, au maximum16 séances simultanées.
Les actions attendues plus de60secondes échouent avant tout tour distant.
L'autorisation, le personnage et le roster sont revérifiés avant l'envoi.
Le délai d'un tour est120secondes, plafonné par la durée restante du jeton humain.
Les lectures SSE ont un délai15secondes ; les métadonnées JSON5secondes. La création de liaison autorise30secondes au total pour les lectures initiales des services ; ces budgets incluent la connexion et la lecture.

Les statuts sont `queued`, `running`, `completed`, `failed`, `cancelled` ou
`uncertain`. Les événements `action.*` et `agent.*` partagent le compteur durable
avec le chat, l'état et les jets. Chaque opération utilise un UUID stable. Les UUID distants sont dérivés avec un espace de noms propre à chaque action/acteur pour respecter le namespace global de gm-agents :
identique et même corps retourne le reçu ; changement de corps ou réutilisation
pour une autre commande donne409. L'autorisation actuelle précède toute relecture.

Une coupure SSE déclenche la lecture du reçu de tour existant. Aucun second POST
n'est envoyé. Les événements sont dédupliqués par tour/séquence et identifiés par
UUID5 stable. Après un crash, les tours `running` deviennent `uncertain` : la file
reste arrêtée jusqu'à une réconciliation autorisée. Une absence de reçu ou une
indisponibilité ne prouve jamais qu'aucun effet n'a été exécuté.

Annuler une action en attente la termine immédiatement. Annuler un tour commencé
transmet une intention distante stable ; une annulation ou un délai ne retire
jamais un effet déjà confirmé. Une intention incertaine peut être reprise par le
MJ actuel, même si l'auteur a été exclu. Les opérations de roster utilisent un
reçu persistant séparé dans le même espace d'opérations et ne réinitialisent pas
les budgets, la mémoire ou les anciens reçus.

## Confidentialité et journal

Le client HTTP joint uniquement l'origine gm-agents configurée côté serveur,
avec un jeton de service dédié audience `rpg-gm-agents`, scope `gm-agents:run`.
Les secrets et les JWT ne sont pas conservés dans les actions ; seules les claims
humaines déjà vérifiées nécessaires à la préautorisation sont persistées.

Les événements internes, propositions et refus restent MJ. Les événements publics
d'effet retirent le reçu privé de la fiche ; les erreurs publiques sont génériques.
Le filtre s'applique au direct, à la relecture, au journal et aux totaux paginés.
Les jets distants ne sont pas rediffusés : rpg-table les a déjà confirmés et
journalisés. La table journalise une seule fois narration/effets, après confirmation
distante ; elle n'applique aucun effet de personnage une seconde fois.

## Validation

- `tests/test_agents.py` : FIFO, limites, autorisation, annulation, délais,
  interruption/crash, opérations incertaines, effets conservés et confidentialité.
- `tests/test_agent_client.py` : parsing SSE, limites, erreurs réseau et reçus.
- `tests/test_agents_real.py` : vrais hub/rules/characters/codex/media/gm-agents et
  table HTTP/WS/MCP dans le même runtime ; seul le fournisseur LLM est scripté.
  Coupure SSE après le premier événement, réconciliation sans deuxième tour,
  jet/effet/narration/journal uniques, reconnexion WS et annulation après soin réel.

Après une réponse de création perdue, le MJ peut appeler
`POST /api/v1/sessions/{id}/agent-session/reconcile` sans nouvelle opération.
La table récupère le lien distant par séance ; si aucun lien n’existe, seul
le créateur initial encore autorisé peut renvoyer le corps persisté et son
identifiant d’origine. Une nouvelle langue ou un nouveau roster n’est jamais
injecté dans cette reprise. Le bouton de reprise reste disponible après
rechargement ; une session prête ne déclenche plus de création distante.

## Lancement LC-2

`POST /api/v1/sessions/{uuid}/launch`, corps `{operation_id, lang?}`, MJ actuel uniquement. Pour une session de campagne
existante (hub : `gm_type` `ai`, session `running`, 1 à 12 joueurs avec personnage), crée la table (idempotent) puis la
liaison MJ IA (`Agents.setup`, reçu persistant). Réponse : `{table, agent_session, campaign_ref, players, character_refs,
ready}`. Même `operation_id` : même réponse ; autre opération : 409 ; MJ humain : 409 ; roster vide : 422 ; joueur : 403.
Ensuite les joueurs agissent par `POST /actions` (file `Agents.enqueue/drain` inchangée). Tests : `tests/test_launch_lc2.py`.

## Durée des tours automatiques

`TABLE_AGENT_TURN_TIMEOUT_S` règle la durée des actions joueur liées au MJ IA :
120 secondes par défaut, entier strict entre30et240. Client SSE et worker
utilisent la même valeur ; l’expiration du jeton utilisateur peut raccourcir
cette durée. Les consultations humaines gardent leur limite90s et la file son
délai60s.

Avant le POST SSE, le JWT machine doit couvrir la durée configurée plus15s,
en conservant la marge cache15s. Pour240s, un jeton ayant moins de270s de vie
réelle restante est renouvelé. Un nouveau JWT trop court est refusé avant le
POST. Le TTL Hub300s et tous les contrôles d’expiration/révocation restent
appliqués. Aucun tour n’est rejoué à la suite d’une expiration.

Le profil gratuit120kjetons/240s est une expérimentation séparée du défaut
60k/120s. Les anciens résultats ne sont pas requalifiés ; seule une nouvelle
recette mesurée peut valider son usage. Ce réglage ne rend pas un fournisseur
plus disponible et ne retire aucune limite de budget ou de tours d’outils.
