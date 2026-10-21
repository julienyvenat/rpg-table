# Revue 14 — JWT avant les tours longs

21 octobre 2026, reviewer indépendant `review_free_text_release` : **PASS**.

La recette réelle gratuite a exposé deux `Authentication expired` en cours de
tour : le jeton machine table était encore acceptable à la sortie du cache,
mais ne couvrait plus la durée du flux. Cela affecte tout modèle lent.

Le client exige désormais une durée restante avant le POST SSE : borne du tour
120 s + marge15 s, en conservant la marge cache15 s. Un jeton cache trop court
est renouvelé ; un nouveau jeton insuffisant est refusé avant de démarrer le
tour. La même constante définit la borne du worker et le besoin du client.
Les métadonnées conservent leur politique de cache. Aucun JWT n’est prolongé,
aucune vérification d’autorité GM n’est retirée, aucun tour n’est rejoué.

Validation indépendante :

- 49 tests table PASS (client SSE, queue, contrats sources, appartenance actuelle) ;
- 26 tests GM PASS (pont, combat, barrières d’autorité) ;
- 10 sondes adversariales PASS : TTL courts refusés, TTL suffisant accepté,
  borne du cache et révocation Hub. Les tests ne font aucun achat LLM.

La recette antérieure au correctif reste FAIL. Cette revue valide le correctif
applicatif ; elle ne déclare pas le modèle gratuit ni la production validés.
