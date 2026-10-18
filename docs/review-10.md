# Revue indépendante10 — front et SSO

Commits examinés : `3c0a46b` puis `2475428`. **PASS fonctionnel et sécurité**, après correction de la révocation locale reproduite indépendamment.

La probe initiale `tests/test_review10.py` montrait un chat commité200 après logout pendant identity/check du hub. Le correctif revalide la session opaque après les derniers awaits dans Hub.authorize et après pagination dans Hub.owners ; le contexte porte l’acteur hors des clés JSON. Lectures, mutations et livraison WS sont couvertes sans modifier les clients Bearer backend. Heartbeat vérifie aussi la session après l’appel distant.

Relecture : state/PKCE S256 liés au navigateur et consommés une fois, JWT backend seulement, Cookie host-only/HttpOnly/Secure en production, Origin/CSRF et WS stricts. Le second grant doit conserver même humain/session et usage presence ; aucune présence machine. Logout/expiration ferment/refusent l’autorité locale, y compris requêtes en attente. Stockage privé0600 ; avec PostgreSQL ou mémoire, il faut TABLE_BROWSER_DATA_DIR persistant pour éviter une reconnexion après perte du cache BFF, comme documenté.

Front React relié aux snapshots et commandes serveur, reprise dédupliquée, rendu échappé/CSP, panneaux MJ absents des données joueur, événements IA visibles. Les images utilisent le proxy protégé ; voix chargée seulement après consentement local et clic, sans JWT dans URL ni autoplay. Interface française, langue du récit en/fr et attributions conservées ; aucun calcul autoritaire de dé/initiative/mouvement dans le navigateur.

Vérification indépendante en checkout exact2475428 isolé des travaux13 :

- `tests/test_browser.py tests/test_browser_revocation.py tests/test_review10.py tests/test_api_mcp_contract.py` : **26PASS sans skip en51,77s**, dont la probe rouge initiale inchangée et les refus reads/pagination/sender après logout.
- Deux probes séparées : **2PASS en7,75s**, race initiale et lecture/écriture cookie valide suivies du refus après logout. La seconde probe a été ajoutée après le lot26.
- Preuves réelles fournies et relues : test navigateur humain **1PASS en163,25s**, trois contextes Chromium390px (MJ+deux joueurs), doublePKCE réel, déplacement/chat/dés/narration, secrets, conseil privé, image/voix consentie, replay, logout/expiration et console propre ; bundle/roue/licences vérifiés par Dev. Preuve UI→MJIA deux destinataires `f0f459f` **1PASS en151s**, reliée à la validation13 et son correctif de délai de liaison. Ces passages ne sont pas présentés comme relancés par le reviewer sur2475428 ; le correctif d’autorité est couvert directement par les tests indépendants ci-dessus.

Le PASS10 ne clôture pas la revue13 : driver et rebuild Docker final, preuve PostgreSQL du runtime, suite finale et consolidation11 restent à tracer. Aucun déploiement, modèleLLM payant/live ou voix parlée réelle validé par ce rapport.
