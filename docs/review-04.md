# Revue indépendante — tâche 04

Révision backend examinée : `a2f16e3`, le 2026-10-16, par le reviewer
indépendant du développeur. La clôture de table04 dépend également de la
bascule réelle du consommateur gm-agents, suivie dans son ticket15.

La suite entière du backend a été exécutée indépendamment : **66 PASS,
zéro skip, en89,17s**. Deux tests indépendants supplémentaires dans
`tests/test_review04.py` : **2 PASS**. `git show --check a2f16e3` PASS.

Contrôles backend satisfaits : grammaire additive bornée et consommée
intégralement, tirages serveur, avantage/désavantage, conservation des dés
bruts et contributions signées, refus des paramètres inconnus, opération
idempotente partagée REST/WS/MCP, exclusion avant relecture d'un reçu,
rollback et absence de nouveau tirage après retry.

Les secrets sont filtrés en SQL avant pagination/totaux et exclus du flux
joueur, du replay et des vues MCP. Le test indépendant du vrai journal hub
confirme deux entrées côté MJ et une côté joueur, aucune sentinelle secrète,
avec le même roll_id et event_id que les reçus table. Le token stdio est
rechargé et authentifié à chaque appel ; stdout reste protocolaire.

Défaut identifié sur `a2f16e3` : stdio instancie une autre application et
ses propres Rooms. Quand HTTP et stdio partagent la base, un jet stdio est
persisté mais ne rejoint pas les joueurs WS de l'application HTTP. Le
développeur a confirmé ce chemin et prépare un proxy stdio vers le serveur
autoritaire, avec preuve sur vrai transport HTTP et destinataire WS.
Correctif commité `3a8243d` : stdio transmet les appels au serveur REST
autoritaire via TABLE_SERVICE_ORIGIN fixe et validée, sans ouvrir de base
ni créer de Rooms. Le nouveau test utilise de vrais serveurs hub/table HTTP
et un joueur WS : réception du même roll_id, relecture du fichier JWT et
stdout protocolaire. Le code et git show --check du correctif ont été relus.
Les trois tests ciblés (stdio réel et deux régressions indépendantes) ont
été rejoués par le reviewer après commit : **3 PASS en17,54s**.
Verdict backend : **PASS** sur `3a8243d`.

L'exposition de `roll` ne prouve pas le remplacement de DiceRoller chez
gm-agents : tours et consultations liés doivent utiliser le service table,
sans fallback local, sous identité/scopes hub réels et avec reçus distants.
Aucun PASS complet04 ni statut done avant cette intégration et sa revue.

Intégration consommateur acceptée : gm-agents `87d9969`, revue indépendante
`rpg-gm-agents/docs/review-15.md`, scénario réel rejoué **2 PASS zéro skip**
et deux probes indépendantes PASS. Tours et consultations liés utilisent
effectivement les reçus table ; journal unique et pannes sans fallback prouvés.
Verdict complet tâche04 : **PASS**.
