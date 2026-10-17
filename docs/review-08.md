# Revue indépendante08 — MJ humain

Commit examiné : `b48238f`. **PASS fonctionnel et sécurité**. Checkout temporaire exact isolé des travaux09/10 utilisé pour l’exécution ; aucun code métier modifié.

La narration officielle requiert le MJ humain actuel, scope write et mode human ; publication/reçu/journal sont atomiques et idempotents, public ou GM. La connexion WS observe sous read ; chaque commande conserve son propre scope de mutation. Les contrôles carte/jetons/révélations/initiative/jets secrets déjà acceptés sont réutilisés.

Les trois consultations passent par la file persistante07 et un UUID distant propre à l’action. Résultat strictement applied:false/gm, gardé hors du journal partagé et des pages/totaux/replays joueurs. Aucun effet de fiche ou narration officielle automatique. Validation actuelle avant/après HTTP et sous verrou final, deadline absolue de requête90s plafonnée au JWT, annulation/révocation tardives sans confirmation. Une interruption devient uncertain ; seul l’auteur MJ actuel peut reprendre son reçu privé, un autre MJ peut libérer la file par annulation. Un appel déjà parti peut consommer budget/jet secret ; aucun remboursement ou rollback fictif.

Validation indépendante surb48238f :

- `tests/test_human.py tests/test_human_rooms.py` : **14PASS en8,36s**, droits/modes/namespace, résultat privé, annulation/révocation à la confirmation, deadline et vrais JWT/WS read/write.
- `tests/test_human_real.py` : **1PASS sans skip en54,09s** ; vrais services et même runtime tableHTTP/WS/MCP, LLM seul scripté. Trois consultations/dés secrets/reçus distants réels, narration et journal dédupliqués, absence de fuite live/replay/totaux, chat sans LLM, HP/slots/version/état et mémoire de tour inchangés. Relecture directe des reçus upstream sans nouvel appel LLM/dé.

Dépendance07 acceptée ; frontend/SSO10, médias09, façades11 et finale13 restent distincts. Le checkout temporaire et ses liens de test ont été supprimés après arrêt de la pile.
