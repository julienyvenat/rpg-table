# Revue indépendante — tâche 03

Verdict : **PASS**, le 2026-10-15, par l'agent Architecte/reviewer indépendant
du développeur. Commits métier examinés : `f1f9403` et `93c12a7`.

L'état carte/grille, jetons, positions et phase est persistant. Les remplacements
REST/WS exigent un MJ courant, `table:write`, une version et un identifiant
d'opération ; le propriétaire PJ est dérivé du contexte hub paginé. Une
répétition exacte restitue son reçu et un conflit ne produit aucun effet.

Contrôles réalisés :

- Snapshot restauré après redémarrage, reprise WS et historique mixte chat/état
  ordonné par séquence ; nouvelles versions et événements committés ensemble.
- Projection des jetons GM sur REST, snapshot, replay et livraison WS, avec
  nouvelle autorisation du destinataire avant sérialisation.
- Validation des limites, doublons, positions et champs interdits ; conflits
  d'opération entre chat/état et concurrence avec une seule version gagnante.
- Registre des identifiants jetons conservé après suppression, interdisant
  leur attribution à une autre source ou salle.
- Migrations transactionnelles 1→3, adoption des données 02, rejet d'une version
  future, conservation des messages et de l'outbox pending.

Deux tests indépendants dans `tests/test_review03.py` complètent les tests
développeur : rollback après insertion partielle d'identités puis erreur PJ,
et migration d'une outbox pending 02 suivie d'un nouvel état et d'un redémarrage.
Suite complète du commit exécutée par le reviewer : **33 PASS, zéro skip**
en 54,85 s. Les deux tests indépendants supplémentaires : **2 PASS**.
`git show --check f1f9403` et `git diff --check` PASS.

La phase combat stockée ne prétend pas fournir l'initiative du ticket 06.
Le déréférencement et la validation métier des références codex/media restent
aux tickets 05/09. Le parcours navigateur demeure au ticket 10 et PostgreSQL
reste à vérifier avant conformité production. Aucun défaut bloquant trouvé
dans le périmètre de persistance/reconnexion de cette tâche.

Complément `93c12a7` : état borné à 60 000 octets UTF-8 compacts après
ajout des propriétaires, avant commit ; dépassement refusé 422 et rollback.
Les quatre tests rollback/migration/taille/trames multioctets ont été rejoués
indépendamment après ce commit : **4 PASS**. Snapshot et événement WS réels
vérifiés sous 64 Kio ; `git show --check 93c12a7` PASS. Verdict PASS confirmé.

Validation globale finale sur `93c12a7` : `.venv/bin/pytest -q` → **37 PASS, zéro skip**, en 60,56 s.
