# Revue indépendante11 — façades REST/MCP

Commits examinés : `c05ee59`, intégration front `2475428`, correction du test `8a8c78f`, état combiné `51674d0`. **PASS fonctionnel et sécurité.** Tâche10 déjà acceptée.

Les outils état/mouvement/dés/start/next/end utilisent les contrôleurs REST de la même application, avec DTO stricts, scopes/rôles courants, versions et reçus communs. HTTP métier refuse Origin (y compris vide) et cookies avant tout proxy ; service_info reste public. Le proxy conserve l’identité Bearer, les erreurs structurées sont nettoyées. Les descriptions distinguent jet public state et secret write/MJ. Le stdio garde le fichier privé, l’origine fixe et l’unique runtime HTTP ; aucun fallback de salle/dé local.

Validation indépendante dans un checkout exact isolé :

- Pré-revue `c05ee59` : `tests/test_api_mcp_contract.py`, **8PASS sans skip en26,89s**. Parité REST/MCP et reçus, secrets, combat/mouvement, champs stricts, Cookie/Origin+Bearer et erreurs sûres.
- Intégration `2475428` : stdio et7tests contrats PASS ; un test comparait à tort journal_status, qui passe normalement de pending à sent avec l’outbox. Le reçu métier était identique. Correction `8a8c78f` relue : tous les champs immuables restent comparés et les deux statuts autorisés sont contrôlés.
- Checkout final `51674d0` : contrats REST/MCP et vrai stdio PASS dans le lot indépendant **50PASS sans skip en36,50s**, avec tests client/reprise et probe reviewer13. JUnit `/tmp/table-review-final-authority.xml`. Le stdio recharge réellement le fichier JWT privé, refuse le jeton changé, conserve le reçu après restauration et diffuse au pair WebSocket du runtime HTTP.

RNG seul déterministe dans le test mécanique ; identité/hub/persistance/transports restent réels. Le PASS11 ne clôture pas13, qui porte la partie complète, PostgreSQL et l’image finale.
