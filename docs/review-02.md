# Revue indépendante et sécurité — tâche 02

Verdict : **PASS**, le 2026-10-15, par l'agent Architecte/reviewer indépendant
du développeur. Commits examinés : `8adfd47` et correctif `8918012`.
Périmètre : backend des salles, identité, présence locale, chat et journal.

Exigences vérifiées :

- JWT RS256 audience table, claims typés, JWKS borné et rotation, refus des
  jetons incorrects et de l'issuer dev en production.
- Appartenance actuelle au vrai hub, client machine alloué, session running
  et participant joueur présent avec fiche assignée. Recherche dans toutes
  les pages nécessaires du contexte ; aucun privilège admin implicite.
- Isolation des sessions et campagnes, identité de l'auteur imposée,
  exclusion vérifiée avant écriture et livraison, expiration inactive.
- Présence locale dédupliquée par sujet ; commandes et corps stricts,
  refus des JWT en URL et des accès navigateur à cette phase.
- Chat/outbox atomiques, retries idempotents et restitution après redémarrage ;
  écriture dans le journal du vrai hub par service/table. Le worker garde
  pending avec backoff sur panne et marque failed sur conflit 409.
- Files bornées, fermeture des lecteurs lents, limite de taille et débit par
  sujet, erreurs génériques et logs structurés stderr sans contenu sensible.

Corrections intégrées avant acceptation : revalidation de l'expiration après
les appels distants ; débit appliqué aux trames invalides avant parsing ;
activation effective du logger dans la CLI. Le test indépendant
`tests/test_review02.py` retarde une vraie réponse hub jusqu'après expiration
du JWT et exige le refus 401.

Preuves : 16 tests initiaux exécutés par le reviewer, tous PASS. Après commit
`8918012`, les trois régressions expiration/débit/logs ont été exécutées par le
reviewer : **3 PASS** ; `git show --check 8918012` PASS, code committé et espace
de travail propre avant rapport. Suite finale développeur : **19 PASS, zéro
skip**. Les tests d'intégration utilisent le vrai hub ASGI, son issuer, JWKS,
appartenance et journal ; seuls les comptes/contenus initiaux sont seedés.

Limites acceptées : absence du frontend SSO et du renouvellement de présence
humaine depuis le navigateur, explicitement réservés au ticket 10 ; le hub
refuse les heartbeats machine et la table refuse une présence périmée.
L'état de jeu complet et les migrations relèvent du ticket 03. TLS/proxy,
PostgreSQL et parcours navigateur ne sont pas démontrés par ces tests ASGI.
Ces limites ne bloquent pas le backend de la tâche 02 et ne constituent pas
une validation de la partie complète.
