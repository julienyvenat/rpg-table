# Validation PostgreSQL de la persistance table

Preuve locale du18octobre2026 : **6tests PASS, zéro skip, 6,10s** sur
`postgres (PostgreSQL) 17.11 (Debian 17.11-1.pgdg13+2)`.
Image `postgres:17`, identifiant testé :
`sha256:327daa8fae7178d61f93142f146b098467b345e10997b9eb79f63bd58e5c8f3c`.
Base métier inspectée avant la preuve : `785f5e6` ; ce document, les tests et
le lanceur sont livrés ensemble dans le commit thématique13.

Commande reproductible depuis le dépôt, avec accès Docker déjà configuré :

```bash
.venv/bin/python tests/support/postgres_proof.py
```

Le lanceur utilise `sg docker -c`, crée un conteneur PostgreSQL éphémère avec
nom aléatoire et expose5432 sur **127.0.0.1 uniquement**, port hôte aléatoire.
Le mot de passe est généré en mémoire et fourni à Docker dans un fichier privé
0600 sous un répertoire0700 ; il ne figure pas dans la commande ni les logs.
Le démarrage attend le serveur TCP final, pour éviter le serveur Unix temporaire
d'initialisation de l'image. La version et l'identifiant d'image sont affichés,
jamais les credentials ni l'URL complète. Le JWT et les services distants ne
participent pas à ces tests : la preuve porte sur la persistance PostgreSQL.

Chaque test crée un schéma indépendant dans une base jetable et ne supprime que
ce schéma. La fixture exige simultanément le driver `postgresql+psycopg`, une
adresse loopback, un nom de base commençant par `rpg_table_test_`, aucune option
URL fournie par l'appelant et le commentaire de base exact
`rpg-table disposable PostgreSQL integration tests`. Le lanceur ajoute ce
marqueur uniquement dans son propre conteneur. Une base non explicitement
marquée est refusée avant toute création de schéma. Les pools sont fermés avant
suppression du schéma. Le bloc finally du lanceur supprime seulement le conteneur
qu'il a effectivement créé, avec ses volumes anonymes, puis le répertoire de
credentials. Aucun prune, volume partagé, base de production ou déploiement
n'est utilisé. Le dernier passage a confirmé le nettoyage intégral.

Le mode optionnel destiné à une base de tests déjà préparée utilise
`TABLE_TEST_POSTGRES_URL` et la commande suivante ; l'URL reste dans
l'environnement privé, sans apparaître dans la ligne de commande :

```bash
.venv/bin/pytest -q tests/test_postgres.py --tb=short
```

Sans variable, les6tests sont explicitement ignorés, sans simuler une validation
PostgreSQL. Le driver est disponible via l'extra `integration` du projet.

Les scénarios exercés utilisent les vrais modèles, migrations, transactions et
requêtes SQL du service, avec deux Store et deux pools indépendants :

- Initialisation simultanée du même schéma vide, migrations1à6, tables finales
  et version6 ; adoption de l'ancien schéma non versionné sans perdre chat et
  statut de livraison ; migration d'un schéma5 avec conservation de JSON,
  état, compteur de version, chat et outbox en attente.
- Deux remplacements d'état à la même version : une seule validation et un
  conflit409 ; retry identique inchangé ; collision intercommandes refusée.
  Réutiliser l'identité d'un token dans une autre salle échoue avec rollback
  complet, sans incrément de version.
- Deux jets simultanés de même opération : une seule génération persistée,
  même reçu, un seul incrément de séquence et une seule entrée outbox. Une
  requête modifiée conserve le409. Reconstruction du Store, projections MJ/PJ,
  filtrage des secrets avant comptage et pagination, reprise et livraison de
  l'outbox vérifiés.
- Réception idempotente d'action entre deux pools, ordre FIFO et claim exclusif.
  Un second claim reste bloqué pendant une action active ; après redémarrage,
  une action interrompue devient uncertain et bloque la suivante. Une frame
  de narration dupliquée produit un seul événement et une seule entrée journal.
- Reçus de synchronisation roster et de narration humaine conservés après
  reconstruction ; double publication concurrente idempotente ; publication
  média privée et reçu durable. Exécution de la vraie requête09
  `Activity.payload['asset_ref'].as_string()` avec filtre de visibilité, count
  SQL et référence absente ; aucun média privé dans les événements joueur.

Cette preuve complète les tests SQLite et les intégrations HTTP/navigateur.
Elle ne valide pas un déploiement distribué de toute la plateforme, l'authentification
sur PostgreSQL des services frères ou un basculement multi-instance des connexions
WebSocket en mémoire. Les écritures persistantes et claims couverts sont
sérialisés par le verrou transactionnel PostgreSQL du Store ; la migration
utilise son verrou distinct.
