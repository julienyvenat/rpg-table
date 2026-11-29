# Claude comme MJ IA — côté table (YVE-71, lots 3 et 4)

CDC « Claude comme MJ IA » v1.0 (validé le 27/11/2026), exigences CM-9 à CM-15. Le Claude d'un membre, avec son
abonnement personnel, mène la partie par la passerelle MCP unique de rpg-gm-agents (`/claude/mcp`, lot 2). La passerelle
relaie ses outils de jeu au MCP de la table avec le jeton de service de gm-agents et le sujet du membre (`operator_sub`).
**La table fait foi** : elle revérifie ce membre à chaque appel et applique la supervision de l'hôte.

## Qui peut mener

- La campagne a un MJ IA (`gm_type: ai` au hub). L'hôte choisit dans sa console lequel mène :
  `POST console/ai/driver {operation_id, driver: internal|claude, operator?}`.
- `operator` doit être MJ de la campagne. Le profil MJ de la passerelle n'est donné qu'aux MJ (CM-3, CM-18). Un joueur
  donne 422 `claude_operator_not_gm`.
- À chaque appel de Claude, la table vérifie trois choses :
  - le jeton est un jeton de service, MJ de la campagne ;
  - `ai.driver = claude` et le même membre ;
  - le membre est toujours MJ actif au hub (`identity/check`).
  Sinon : 403, ou 409 `claude_not_designated`.
- Quand le MJ IA change, les actions que Claude avait prises sans y répondre reviennent en file pour le MJ IA interne,
  s'il est relié. Sinon, elles sont closes : la file ne se bloque jamais (CM-15).
- Les joueurs reçoivent l'événement public `console.driver` `{suspended, controller, driver, operator}`. Leur écran
  indique : « Le MJ de cette partie est le Claude d'un MJ de la table ». C'est la décision du 25/11 : les joueurs sont
  informés, sans demande d'accord.

## Boucle de jeu (CM-9 à CM-11)

| REST (jeton de service gm-agents) | MCP | Rôle |
|---|---|---|
| `GET /api/v1/ai-gm/sessions?campaign_ref&operator_sub` | `claude_find_sessions` | Tables de la campagne confiées à ce Claude |
| `POST /sessions/{id}/ai-gm/wait` `{operator_sub, timeout_s?, since_seq?}` | `claude_wait_for_event` | Attente (long polling) |
| `GET /sessions/{id}/ai-gm/state?operator_sub` | `claude_current_state` | État courant, vision MJ, travaux en attente |
| `GET /sessions/{id}/ai-gm/summary?operator_sub` | `claude_session_summary` | Résumés écrits, narrations, actions et jets récents |
| `POST /sessions/{id}/ai-gm/narrations` | `claude_narrate` | Narration publique, lue à voix haute |
| `POST /sessions/{id}/ai-gm/summaries` | `claude_write_summary` | Résumé de session dans le journal (MJ seulement) |
| `POST /sessions/{id}/ai-gm/journal` | `claude_log_tool` | Lecture faite par Claude, journalisée pour l'hôte |

Les jets et le mode passent par les outils MCP existants du MJ IA : `hidden_roll` (jet demandé au joueur ou jet secret,
voir [hidden-rolls.md](hidden-rolls.md)), `list_hidden_rolls`, `get_table_state` et `set_mode`. Claude ne lance jamais de
dés (CM-7) : la table les tire, ou le joueur visé les lance sur son téléphone.

### Outil d'attente

- L'appel reste ouvert jusqu'à un événement ou jusqu'au délai, au plus `TABLE_CLAUDE_WAIT_MAX_S` (50 s par défaut,
  entre 5 et 600 s). Chaque diffusion de la salle le réveille, et il relit la base au moins une fois par seconde.
- Pourquoi 50 s : claude.ai abandonne un appel d'outil d'un connecteur vers 60 s, alors que sa documentation annonce
  240 s. À mesurer avec un vrai Claude (CDC §16). Claude rappelle aussitôt, et l'attente ne consomme presque rien.
- Réponse : `{events, pending, cursor, status, timed_out, instructions}`.
  - `events` contient ce qui est nouveau :
    - `player_action` : une action en file est remise à Claude ; elle passe `running` (« Votre action est en cours… ») ;
    - `roll_completed` : un jet demandé par le MJ IA vient d'être lancé ; il porte le total, la difficulté et l'issue, pour
      Claude seulement ;
    - `chat` : message à la table, ou message privé au MJ ;
    - `player_roll`, `table_changed` (mode forcé, pause, annulation par l'hôte), `control` (suspension, reprise, reprise en
      main, changement de MJ IA, narration retirée), `host_narration`, `action_cancelled`.
  - `pending` redonne, à chaque appel, les actions sans réponse, les jets dont l'issue reste à narrer et les jets qui
    attendent le joueur. Une coupure n'en perd aucun : ils ne disparaissent qu'une fois narrés.
  - `status` vaut `active`, `suspended` (l'hôte a suspendu le MJ IA) ou `human` (l'hôte a repris la main). Dans les deux
    derniers cas, rien n'est remis à Claude.
- Un nouveau Claude commence au moment où l'hôte le choisit, avec un curseur côté table. `gm_current_state` et
  `gm_session_summary` lui donnent le passé (CM-10). `since_seq` relit le journal.
- Quand l'hôte rechoisit un Claude (le même ou un autre), les actions remises sans réponse reviennent en file pour lui.

### Narration

- `narration.published` (`by: claude`, `speaker` facultatif pour la réplique d'un PNJ) est affichée sur tous les écrans
  et lue par la TV, avec la même voix que la narration d'un MJ (CM-11). rpg-media n'a pas encore de voix Qwen de PNJ :
  le nom du PNJ est affiché et la voix reste celle du narrateur.
- `in_reply_to` (actions remises à Claude) et `resolves` (jets lancés) sont close dans la même opération : action
  `completed`, jet `resolved`.
- Idempotence : une narration rejouée avec la même `operation_id` rend le même reçu. La passerelle dérive cette
  opération du membre, de la table et du contenu. Une action déjà répondue donne 409 `action_not_pending`.
- CM-8 : une narration qui cite une difficulté chiffrée est refusée avec 422 `hidden_difficulty_cited`. Exemples :
  « DD 15 », « DC 12 », « difficulté de 14 », « seuil : 10 ».

## Supervision (CM-12 à CM-15)

- **Journal** ([host-console.md](host-console.md)) : il contient en plus :
  - les narrations de Claude, retirables ;
  - les jets qu'il a demandés ou tirés en secret, avec leur statut ;
  - ses lectures (`ai.tool` : outil, arguments, code) ;
  - le résumé écrit ;
  - l'alerte « ne répond plus ».
- **Suspendre, reprendre, reprendre la main, forcer un mode** : ce sont les commandes de la console. Les écritures de
  Claude reçoivent 409 `ai_gm_suspended`. Reprendre la main clôt l'action que Claude méditait.
- **Annuler** : les commandes existantes s'appliquent (action en file ou en cours, dernier changement de la table). En
  plus, **retirer une narration** : `POST console/undo {entry_id: narration/<id>}`. La narration disparaît des écrans
  (`narration.retracted`) et n'est plus lue à voix haute.
- **« Le MJ réfléchit… »** (CM-14) : l'événement public `ai.status {thinking, unresponsive}` est aussi présent dans
  `browser-context.ai_control`. Claude « réfléchit » quand on lui a remis une action ou un jet et qu'il n'est pas
  revenu attendre.
- **Ne répond plus** (CM-15) : une vigie tourne toutes les 5 s. Si Claude a du travail (action ou jet remis sans
  réponse, action en file ou jet lancé qu'il n'est pas venu prendre) et n'a rien appelé depuis
  `TABLE_CLAUDE_SILENCE_S` (180 s par défaut, compté dès sa désignation s'il ne s'est jamais connecté), elle écrit `ai.alert` (journal, MJ seulement) et passe
  `ai.status.unresponsive`. La table affiche « Le MJ ne répond plus. L'hôte est prévenu », et la console propose de
  reprendre la main ou de confier la partie à un autre MJ IA. La relève automatique selon l'ordre de l'hôte est livrée
  par YVE-72 (lot 5). Le prochain appel de Claude lève l'alerte.

## Données

Deux tables additives, créées si absentes à chaque démarrage (sans numéro de version de schéma, comme les zones et les
scènes) :

- `ClaudeLink` : curseur, jets annoncés, signes de vie et alerte ;
- `ClaudeClaim` : actions remises à Claude. Au redémarrage, elles ne deviennent pas « à vérifier » : elles lui sont
  redonnées.

La branche fusionne `main` (jets cachés, schéma 12). La console passe donc en version 13.

## Tests

- `tests/test_claude_gm.py` (vrai hub, vrais JWT) :
  - désignation par l'hôte ;
  - droits de la passerelle ;
  - trois tours action → jet → narration ;
  - difficulté refusée ;
  - rejeu ;
  - suspension et reprise en main ;
  - coupure et vigie ;
  - bascule vers le MJ IA interne ;
  - narration retirée ;
  - résumé et état ;
  - journal des lectures ;
  - migration 13 → 14.
- `tests/test_claude_gm_gateway_real.py` : client MCP de test → vraie passerelle rpg-gm-agents → vraie table → vrai hub.
  C'est le scénario d'acceptation complet.
- `tests/test_claude_gm_browser.py` : console de l'hôte et téléphone à 390 px. Captures dans `docs/proofs/claude-mj/`.
