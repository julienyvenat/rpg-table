# Pré-revue indépendante11 — façades REST/MCP

Commit examiné : `c05ee59`. **Code et conformance examinés PASS ; clôture11 en attente du PASS10 et validation du code final combiné.**

Les outils état/mouvement/dés/start/next/end utilisent les contrôleurs REST de la même application, avec DTO stricts, scopes/rôles courants, versions et reçus communs. HTTP métier refuse Origin (y compris vide) et cookies avant tout proxy ; service_info reste public. Le proxy conserve l’identité Bearer, les erreurs structurées sont nettoyées. Les descriptions distinguent jet public state et secret write/MJ. Le stdio garde le fichier privé, l’origine fixe et l’unique runtime HTTP ; aucun fallback de salle/dé local.

Validation indépendante dans un checkout exact isolé des travaux10 : `tests/test_api_mcp_contract.py` **8PASS sans skip en26,89s** (après raccordement des dépendances de test du checkout). Parité REST/MCP et mêmes reçus, état secret projeté, combat/mouvement, champs stricts, Cookie/Origin+Bearer refusés et erreurs sûres. RNG seul déterministe dans le test mécanique ; identité/hub/persistance/transport sont réels.

Le développeur fournit `tests/test_api_mcp_contract.py tests/test_dice_stdio.py`9PASS64,12s, dont vrai stdio/fileJWT et diffusion peerHTTP. Pas de nouvelle pile complète lancée pendant l’intégration navigateur IA concurrente. Le protocole/stdIO devra rester validé après intégration10 ; aucun done11/AUTO-DOC anticipé. Checkout temporaire supprimé.
