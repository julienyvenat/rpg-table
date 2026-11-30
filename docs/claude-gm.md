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
  par YVE-72 (lot 5, ci-dessous). Le prochain appel de Claude lève l'alerte.

## Plusieurs Claude MJ et relève (YVE-72, lot 5 : CM-15, CM-18 à CM-21)

### MJ principal et assistants (CM-19)

- L'hôte nomme les assistants dans sa console : `POST console/ai/assistants {operation_id, assistants: [sub…]}`, liste
  complète, 4 au plus. Chacun doit être MJ de la campagne (422 `claude_operator_not_gm`) et jamais le principal (422
  `claude_assistant_is_principal`). Désigner un assistant comme principal le retire des assistants.
- **Une seule voix narrative** : la narration et le résumé d'un assistant sont refusés par la table (409
  `claude_assistant_only`). La passerelle refuse en plus ses jets et ses changements de mode.
- L'assistant suit la partie :
  - `claude_wait_for_event` lui rend `status: assistant`. Il y voit les narrations du principal (`narration`) et les
    notes des autres MJ (`gm_note`). Ses `pending` sont en lecture seule : il ne prend aucune action.
  - `claude_current_state` et `claude_session_summary` lui sont ouverts.
  - Ses appels ne comptent pas comme signe de vie du principal : ils ne lèvent pas l'alerte et ne déplacent pas son
    curseur (table `ClaudeAssistantLink`).
- Notes entre MJ : `POST /sessions/{id}/ai-gm/notes` (MCP `claude_send_note`)
  `{operator_sub, operation_id, text, kind: npc|monster|rules|note, speaker?}`.
  - Activité `ai.note`, visible du MJ seulement, jamais des joueurs, et inscrite au journal de la console.
  - Elle est remise dans `claude_wait_for_event` aux autres Claude MJ de la table.
  - Le principal en fait ce qu'il veut : il publie lui-même la réplique d'un PNJ avec `speaker`.
- `claude_find_sessions` rend aussi les tables où le membre est assistant. Chaque élément porte `role`
  (`principal` | `assistant`). Pour le principal, il porte aussi `connected` (un appel d'attente est ouvert) et `idle_s`
  (secondes depuis son dernier appel ou sa désignation). Le script local de relève de gm-agents s'en sert.

### Relève automatique annoncée (CM-21)

- Quand la vigie déclare le principal injoignable (`ai.alert`), la console annonce le suivant de l'ordre de relève :
  `relief.pending {to, auto: true, from, apply_at}`.
  - Le suivant est l'entrée qui suit le MJ actif dans l'ordre, ou la première si le MJ actif n'y figure pas.
  - Le MJ actif est sauté, ainsi que le MJ IA interne tant qu'il n'est pas relié.
  - Sans ordre, ou au bout de l'ordre, rien n'est annoncé : l'alerte reste à l'hôte.
- Les joueurs voient « Changement de MJ » : événement public `ai.handover {phase: announced|applied|cancelled, to}`, où
  `to` est seulement le genre de MJ (`claude`, `ai` ou `human`). Il est aussi présent dans `browser-context.ai_control.handover`
  pour qui arrive. Le bandeau reste affiché jusqu'à la première narration du nouveau MJ.
- La vigie applique la relève après `TABLE_RELIEF_GRACE_S` (30 s par défaut, de 0 à 600) si l'hôte ne l'a ni annulée ni
  redirigée. Une relève annoncée à la main par l'hôte ou par le MJ IA s'applique de la même façon.
  - Avant d'appliquer, la table revérifie le MJ annoncé. Le Claude d'un membre doit être encore MJ au hub, et le MJ IA
    interne relié. Sinon, la main passe au suivant de l'ordre.
  - Claude : `ai.driver = claude` pour ce membre (`claude.by = relief`). Les actions remises au Claude précédent lui
    reviennent en file, jamais appliquées deux fois. Il est guetté dès ce moment, comme après une désignation.
  - MJ IA interne : `ai.driver = internal`.
  - MJ humain : l'hôte « reprend la main » (`controller: human`). Les actions que Claude méditait sont closes.
  - Journal : `console.relief_applied` (ou `console.relief_failed`). Écrans : `console.driver` ou `console.taken_over`, puis
    `ai.handover applied`.
- Une décision de l'hôte sur le MJ IA pendant le délai **annule** la relève annoncée : l'hôte a choisi
  (`console.relief_cancelled`, `ai.handover cancelled`). Cela vaut pour reprendre la main, suspendre, reprendre ou confier la
  partie.
- Par sûreté, la relève n'est jamais appliquée si le MJ qui a la main a changé entre sa lecture et son écriture : la
  vérification au hub est asynchrone.
- Une narration de l'ancien principal qui arrive pendant la relève est refusée dans la transaction même
  (`claude_not_designated`).
- Limites connues :
  - Une relève vers un MJ humain laisse `ai.driver` sur l'ancien Claude : si l'hôte clique ensuite « Rendre la main au
    MJ IA », il la lui rend. L'hôte choisit d'abord un autre MJ IA s'il le faut.
  - La relève automatique n'est tentée qu'au moment de l'alerte : un ordre complété après coup ne la relance pas, et
    l'alerte reste à l'hôte.
- Le Claude déclaré injoignable rappelle avant l'application : une relève automatique que l'hôte n'a pas choisie est
  retirée (`console.relief_withdrawn`, `ai.handover cancelled`).
- Un Claude de relève qui ne vient jamais est déclaré injoignable à son tour, après `TABLE_CLAUDE_SILENCE_S` : la main
  descend l'ordre. Au bout de l'ordre, l'hôte garde l'alerte. La partie n'est jamais bloquée (CM-15).

## Données

Deux tables additives, créées si absentes à chaque démarrage (sans numéro de version de schéma, comme les zones et les
scènes) :

- `ClaudeLink` : curseur, jets annoncés, signes de vie et alerte ;
- `ClaudeClaim` : actions remises à Claude. Au redémarrage, elles ne deviennent pas « à vérifier » : elles lui sont
  redonnées ;
- `ClaudeAssistantLink` (YVE-72) : curseur de chaque MJ assistant.

Les assistants, la relève annoncée (`apply_at`, `auto`, `from`) et la dernière relève (`relief.last`) sont stockés dans
`ConsoleState` : c'est du JSON, sans migration de schéma.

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
  YVE-72 ajoute le choix des assistants, la relève annoncée annulable et le bandeau « Changement de MJ »
  (`claude-handover-390.png`).
- `tests/test_claude_relief.py` (YVE-72, vrai hub) :
  - assistants (droits, une seule voix narrative, notes, journal) ;
  - relève annoncée puis appliquée ;
  - annulation ou redirection par l'hôte ;
  - retrait quand le principal revient ;
  - sauts dans l'ordre et Claude de relève silencieux ;
  - absence d'ordre.
- `tests/test_claude_relief_gateway_real.py` (YVE-72) : acceptation de bout en bout, avec deux Claude MJ, la vraie
  passerelle, la vraie table et le vrai hub. L'assistant joue le tavernier sans narrer. Une coupure du principal donne la
  main au suivant de l'ordre, annoncée sur la table. Le script local de relève lance (en simulation) Claude Code.
