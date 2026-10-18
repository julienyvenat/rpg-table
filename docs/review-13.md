# Préflight de revue finale13

**En cours, aucun verdict final.** Les tâches10/11 ne sont pas encore acceptées ; aucune clôture13 ni de l’objectif.

| Preuve | État / référence |
| --- | --- |
| Identité actuelle, salles, isolation, replays/outbox, opérations et limites | Revues02–03, corrections d’autorité ultérieures07–09 ; régression finale à vérifier sur code figé |
| Dés serveur/publics/secrets, historique et journal unique | Revue04, vraie chaîne gm15, revues06–08 ; façades11 à accepter |
| Battlemap, PJ/PNJ sourcés, combat, initiative et mouvements persistants | Revues05–06, characters13/14 et hub13 ; parcours navigateur final à relier aux preuves |
| TourIA réel via gm, reprise/annulation, effets conservés | Revue07, gm17/18 ; vérifier le déclenchement frontend et la restitution deux joueurs |
| MJ humain, conseils privés et narration officielle | Revue08,14 tests et vraie chaîne indépendante54,09s |
| Publication/fichiers média, voix opt-in et révocation | Revue09,42 tests et vraie chaîne indépendante50,01s ; consentement navigateur10 à accepter |
| React390px, deux joueurs+MJ, SSO humain/presence sans lobby, reconnexion |10 en développement, revue et preuve finale attendues |
| REST/MCP HTTP/stdio, scopes, paramètres, Origin/cookies, erreurs |11 en développement, revue attendue |
| Packaging Docker final avec assets de jeu, runtime/volume/health/privé |12 validée sur app73f8b8b ; rebuild et smoke sur code final nécessaires |
| Persistance/concurrence sur PostgreSQL | Preuve locale éphémère en préparation ; aucune DB de production |

Le dernier test navigateur doit utiliser les vrais services/authentifications et montrer une partie jouable : état/chat, dés publics/secrets, carte/jetons/initiative, actionIA ou narrationMJ avec deux destinataires et reconnexion, image et consentement voix. Les preuves backend déjà acceptées peuvent être réutilisées pour leurs invariants ; leur couverture sera reliée au scénario UI, sans présenter une somme de widgets isolés comme une partie complète.

Contrôles de sécurité finaux : tokens backend seulement ; state/verifier et code liés/uniques ; double grant même humain/session ; Origin+CSRF navigateur et Origin strict WS ; absence de secrets sur direct/replay/totaux/journal, exclusion et expiration ; aucune mutation distante en double au retry. Le logout/retrait doit fermer/refuser la session et la présence ; aucune présence machine de remplacement.

Suite finale pertinente et checks build/TypeScript, statut Git et commits identifiés ; scopes et contrats existants uniquement. Le runtime Docker final doit contenir le bundle React réellement servi et conserver les protections12. PostgreSQL doit couvrir migrations/restart et transactions réelles (reçus, séquences, rollback, concurrence et requête JSON des publications), au-delà d’un healthcheck.

Les fournisseurs déterministes et le LLM scripté valident l’intégration des services, pas une qualité de modèle/voix ou un fournisseur payant live. Aucun déploiement Traefik/HTTPS public, push, clôture de plateforme ou archiveAIGM n’est inclus. Le verdict final et les liens de preuves seront écrits après les PASS10/11 et validations finales.
