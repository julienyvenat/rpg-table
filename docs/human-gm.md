# MJ humain

Le mode vient du contexte courant du hub. Une campagne `human` n'envoie ni le
chat ni la narration à un agent. Les actions automatiques de joueur reçoivent409.
Le MJ conserve les commandes déjà autoritaires de carte, jetons, révélations,
initiative, tours et jets secrets ; elles utilisent les mêmes droits, versions,
validations de sources et reçus que dans les autres modes.

Les routes suivantes sont relatives à `/api/v1/sessions/{uuid}`. Elles exigent
un humain actuellement MJ, une session running, le scope `table:write` et le mode
humain courant, y compris pour relire un reçu.

| Commande | Corps | Résultat |
|---|---|---|
| `POST /narrations` | `{operation_id,text,visibility?,lang?}` | Narration officielle persistée, événement `narration.published` et journal hub |
| `POST /consult/narrator` | `{operation_id,text,scene_context?,lang?}` |202 action privée de conseil narratif |
| `POST /consult/scene` | `{operation_id,text,lang?}` |202 action privée d'ambiance, aucun média généré |
| `POST /consult/arbiter` | `{operation_id,text,character_ref,lang?}` |202 proposition mécanique, personnage du roster réel requis |

La narration admet16000 caractères sous la limite de trame ; la consultation2000,
son contexte narratif1500. La visibilité de narration est `public` par défaut ou
`gm`. Les champs d'identité, de mode et de résultat du client sont refusés. Le MJ
publie explicitement une proposition dans une nouvelle narration : aucune réponse
IA ne devient automatiquement un événement officiel, une révélation ou un effet.

Les commandes WS équivalentes sont `narration.publish` et `consult.request` ; cette
dernière ajoute `kind: narrator|arbiter|scene` au corps. Les scopes de mutation sont
vérifiés par chaque autorité ; la connexion et l'observation WS exigent `table:read`.

## Consultations privées

Le MJ initialise d'abord la liaison gm-agents par la commande explicite du
[pont](agents.md). La file FIFO, les délais d'attente, reçus, limites et états sont
partagés avec les actions. La requête JSON distante est bornée à90secondes et à
la durée restante de l'autorisation humaine. L'UUID distant stable est propre à
l'action ; une coupure ne crée jamais une nouvelle consultation sous un autre UUID.

`GET /actions/{uuid}` retourne `result` seulement au MJ. Le résultat est persistant,
strictement `applied:false`, visibilité `gm`. Les propositions/consultations ne sont
pas ajoutées au journal partagé. Les totaux, pages, événements live et replays
joueurs excluent ces actions et leurs résultats. Un jet de consultation est secret,
réalisé par l'autorité de dés habituelle ; aucun slot, PV, condition, inventaire ou
mémoire de tour n'est appliqué par une consultation.

L'autorisation est vérifiée avant l'envoi, après la réponse et sous le verrou de
salle avant la confirmation locale. Un changement de mode, d'affectation ou une
exclusion empêche une confirmation tardive. Le conseil demeure une proposition.

Une interruption distante donne `uncertain` ; l'auteur MJ encore autorisé peut
utiliser `POST /actions/{uuid}/reconcile`. Le même POST distant idempotent relit
le reçu gm-agents ; un reçu pending/changé ne relance pas le LLM. Un autre MJ ne
peut pas se substituer à l'auteur pour cette relecture privée. Il peut annuler la
proposition incertaine et libérer la file : aucun effet de fiche ne peut en dépendre.

`DELETE /actions/{uuid}` annule immédiatement une consultation en attente ; un
appel déjà parti peut encore consommer son budget ou confirmer un jet secret.
Son résultat tardif n'est pas publié. Une annulation n'affirme aucun remboursement
ou rollback d'un jet déjà confirmé.

## Validation

`tests/test_human.py` couvre les droits, modes, namespace, propositions privées,
idempotence, annulation et révocation à la frontière de confirmation.
`tests/test_human_real.py` utilise les vrais services hub/characters/rules/codex/
media/gm-agents et le même serveur table HTTP/WS/MCP. Seul le LLM est scripté :
les trois consultations, jets secrets et reçus distants sont réels ; les PV, slots,
versions et mémoire de tour restent inchangés, le replay/journal joueur ne fuit pas
les propositions, et le chat ne déclenche aucun appel LLM.
