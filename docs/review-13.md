# Revue finale indépendante13 — objectif rpg-table

**PASS fonctionnel, sécurité et intégration.** Code fonctionnel figé `51674d0`, preuves développeur commitées `7b372ec`. Les tâches01–12 sont done après leurs revues PASS ; la tâche13 et l’objectif table sont acceptés. La roadmap est actualisée pour table uniquement.

## Définition de fini et preuves

| Exigence | Vérification et preuve |
| --- | --- |
| Plusieurs joueurs et MJ en temps réel, reconnexion sans perte | Deux parcours Chromium réels sur51674d0 : **2PASS sans skip en157,00s**, MJ humain+deux joueurs puis MJIA+joueur ; doublePKCE, présence humaine, chat, déplacement autorisé et replay dédupliqué. Captures390px inspectées par le reviewer ; [preuves](validation-13.md). |
| Dés côté serveur, publics/secrets et journal hub | Revues04/06/07 et vraie chaîne agents ; lot final REST/MCP/stdio indépendant, jet public reçu une fois, jet secret projeté hors joueurs. ScénarioIA final : un jet, un effet et une narration au journal, identités d’événement uniques après rechargement. |
| Battlemap et personnages/PNJ sourcés, initiative et tours réels | Revues05–06 et intégrations réelles battlemap/combat acceptées. Le test navigateur humain final manipule les jetons PJ et leur déplacement ; le combat/initiative est vérifié par les scénarios backend réels06 et le contrat indépendant REST/MCP start/next/move/end, pas présenté comme une action de ce scénario navigateur. |
| MJIA via gm-agents | Tour déclenché dans la vraie UI : même narration aux deux destinataires, un emplacement de sort consommé, un seul POST de tour/jet/effet après recharge, langue anglaise et attributionCC-BY conservées. Chaîne actions/SSE/annulation réelle supplémentaire **1PASS91,08s** ; fournisseurLLM scripté. |
| MJ humain, images et voix | Revues08–09 acceptées, parcours final humain : narration officielle, conseil privé absent des joueurs, image source réellement chargée, voix après consentement et clic seulement, retrait de consentement et absence d’autoplay. Les fournisseurs image/audio sont déterministes. |
| API REST/MCP HTTP et stdio | Revue11 PASS, rapport2db7d13. Runtime HTTP commun, scopes/rôles courants, DTO stricts, reçus identiques, isolation et refus Origin/cookies ; vrai stdio avec fichierJWT privé/rechargé et diffusion au pairWS. |
| Persistance SQLite et PostgreSQL | Socle195PASS ; six skips PG explicitement remplacés par **6PASS0skip sur PostgreSQL17.11 réel**, migrations/adoption/restart, deux pools concurrents, CAS/reçus/outbox, claims FIFO et requêtes JSON de publications. Pas d’hypothèse SQLite transposée sans exécution. |
| Docker final avec front | Même image finale pour smokes SQLite et PostgreSQL : **PASS**, driver psycopg livré, assetsReact identiques au dépôt/servisHTTP, UID10001, rootfsreadonly, données privées, volume persistant, healthcheck, REST/MCP/WS anonymes refusés, redémarrage et reçus stables. Tous conteneurs/volumes/réseaux de preuve nettoyés. |

Image locale examinée :

```
sha256:7d5a41ef9e96252d689a0f21dbcb9c4a40f02ffbc22a8fd1b61aa02c7da94005
```

## Derniers correctifs et contrôle indépendant

Le client JSON borne l’appel complet, acquisition du jeton comprise :30s pour création de session,5s pour métadonnées, délai explicite conservé pour consultations. La liaison pending peut reprendre après réponse perdue et recharge de page, via lookup sous autorité du MJ actuel. En404 seul le créateur autorisé peut rejouer le corps et l’identité d’opération persistés ; une liaison ready ne génère aucun nouveau POST.

Une probe indépendante sura536c94 a reproduit un POST de création après révocation pendant le lookup404. Correctif51674d0 : revalidation humaine/locale et comparaison du contexte juste avant le retryPOST, puis contrôle final avant adoption. La probe rouge inchangée passe. Le lot indépendant final **50PASS0skip36,50s**, dans un checkout exact51674d0 isolé, comprend reprise/client, contratREST/MCP, vrai stdio et cette probe ; [JUnit conservé](proofs/13/independent-review.xml). Aucun code non commité accepté.

Le test de reçu MCP comparait initialement un statut journal pending pouvant légitimement devenir sent entre deux requêtes. Correctif8a8c78f relu : seuls les champs de livraison asynchrone sont traités séparément ; tous les champs immuables restent comparés et les statuts sont bornés. Aucun changement de contrat métier.

Le socle final **195PASS6skips220,53s** a été lancé sura536c94 avant le dernier correctif ; les40tests ciblés développeur et50tests indépendants couvrent51674d0. Les deux vrais parcours navigateur et les deux smokes d’image ont ensuite réussi sur51674d0. La première attenteIA35s trop courte et la relance réelle91,08s sont consignées ; attente de test portée90s, budget serveur120s inchangé. Les nombres ne sont pas présentés comme une unique exécution intégrale sur le dernierSHA.

## Portée du PASS

La définition de fini du service table est satisfaite en intégration locale. Les preuves, commandes, captures et JUnit sont conservés dans [validation-13.md](validation-13.md) et `docs/proofs/13/`. Les revues01–12 conservent leurs contrôles détaillés, y compris isolation/projections, expiration, logout pendant autorisation distante, Origin/CSRF et stockage serveur des jetons.

Un seul runtime actif est supporté ; les connexionsWS ne sont pas distribuées. Cette acceptation ne clôture pas la plateforme, ses déploiements ou la fin de vie d’AIGM. Aucun push/déploiement public, HTTPS/Traefik en production, fournisseurLLM payant en direct ou qualité de voix parlée n’est revendiqué.
