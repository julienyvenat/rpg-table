# Image Docker et lancement local

Le Dockerfile construit le wheel et toutes ses dépendances dans une étape
builder Python3.12. Il installe ensuite ces wheels sans index dans un venv,
copié seul dans l'image runtime. Aucun compilateur, checkout Git, test,
environnement local, base ou secret ne fait partie du contexte autorisé.
Les assets `rpg_table/static` sont inclus par le wheel. `websockets` est une
dépendance runtime explicite : le serveur WS fonctionne aussi hors de l'extra dev.

rpg-kit : `vendor/rpg_kit-0.1.1-py3-none-any.whl` est contrôlée par `sha256sum -c` puis installée
par son chemin exact (`pip install --no-index --no-deps --force-reinstall`) dans le
venv du builder, sans index ni résolution par nom ; `/vendor` reste dans le builder
et n'entre pas dans l'image finale.

L'utilisateur `table` a UID/GID10001 par défaut ; les arguments de construction
`TABLE_UID`/`TABLE_GID` permettent une autre identité strictement positive.
L'identité root est refusée. Le serveur écoute8000 avec un seul worker et
umask077. Le volume `/var/lib/table`, mode0700, contient le SQLite persistant
(mode0600), ses migrations, événements et reçus. Le HEALTHCHECK lit `/healthz` ;
il vérifie la vie du processus, pas les credentials ou la disponibilité du hub.

`/healthz` (page santé lot 1, contrat dans `docs/conventions-inter-services.md`
de rpg-platform) répond toujours 200 : `status` (`degraded` si la base ne répond
pas au `SELECT 1`, résultat gardé 10 s), `version` (argument de construction
`RPG_VERSION`, `null` sinon), `started_at` et `dependencies.database`. Avec
`X-Sante-Token` égal à `RPG_SANTE_TOKEN` (vide = jamais), il ajoute
`metrics.connections` (sessions actives, connexions WebSocket, latence p50/max
déclarée par les clients dans leur `ping`). Avec le même en-tête,
`GET /healthz/journaux?after=&limit=` rend les 5 000 dernières lignes de log
filtrées, numérotées `seq`, sans les accès à `/healthz` ; sinon 404.

```sh
cp .env.example .env
docker compose config --quiet
docker compose build
docker compose up -d
curl --fail http://127.0.0.1:8003/healthz
```

La base Compose publie uniquement sur loopback, utilise un réseau de projet
privé et porte `traefik.enable=false`. Aucun site n'est mis en ligne. La racine
est readonly, les capacités Linux sont supprimées, no-new-privileges est actif ;
seuls le volume privé et `/tmp` en tmpfs sont inscriptibles. Le volume neuf reçoit
le propriétaire défini à la construction. Garder les mêmes UID/GID pour un volume
existant ; changer les arguments ne réattribue pas ses données.

Les variables d'origines hub/rules/characters/codex/media/gm-agents et de JWT
sont transmises explicitement par Compose. `TABLE_DEVELOPMENT=false` reste le
défaut. Une origine loopback de développement désigne le conteneur lui-même ;
elle ne désigne pas automatiquement le serveur hôte. La base Compose ne monte
aucun credential. `TABLE_DATABASE_URL` y est fixé au volume persistant, même si
le fichier .env propose une URL pratique pour l'exécution directe hors Docker.

Le secret machine table doit être fourni par un fichier privé monté en lecture
seule via une surcharge locale, puis référencé par `TABLE_HUB_SECRET_FILE`.
Exemple de surcharge opérateur (non versionnée) :

```yaml
services:
  table:
    environment:
      TABLE_HUB_SECRET_FILE: /run/secrets/table-hub.secret
    volumes:
      - /chemin/prive/table-hub.secret:/run/secrets/table-hub.secret:ro
```

Le fichier doit être régulier, mode0600, possédé par l'UID du processus dans le
conteneur ; il ne contient que le secret du client machine table enregistré au
hub. Conserver les audiences, scopes et allocations du [contrat backend](rooms.md).
Aucun token ou secret n'est écrit dans .env.example, l'image ou les labels.
Sans identité valide, les routes privées REST/MCP/WS restent refusées.

## Préparation Traefik

`compose.traefik.yaml` est une surcharge volontaire, jamais chargée par le
lancement local ci-dessus. Elle ajoute le réseau externe `net-multimedia`, un
routeur HTTPS et le port backend8000. Ajuster `TABLE_HOST`, l'entrypoint et le
certresolver à l'installation réelle. Le réseau doit déjà exister. Le défaut
`table.example.test` est un exemple et ne publie aucun domaine réel.

```sh
docker compose -f compose.yaml -f compose.traefik.yaml config --quiet
```

Ce ticket vérifie cette configuration sans lancer la surcharge et sans déployer
Traefik. Les connexions longues WebSocket utilisent la même application/port ;
un seul worker est requis pour conserver l'autorité de salle en mémoire.
Le SSO et l'interface de jeu complète demeurent dans leurs tickets respectifs.

## Smoke reproductible

```sh
docker build --tag rpg-table:task12-local .
python3 scripts/docker-smoke.py --image rpg-table:task12-local
```

Si le shell n'a pas encore le groupe Docker accordé au compte, utiliser
`sg docker -c 'docker build --tag rpg-table:task12-local .'` et
`sg docker -c 'python3 scripts/docker-smoke.py --image rpg-table:task12-local'`.

Le script crée un projet unique, un port libre sur127.0.0.1 et un volume neuf,
sans charger .env ni les credentials ambiants. Il vérifie UID/GID, permissions,
rootfs readonly, assets du wheel via HTTP, REST et MCP sans identité, véritable
upgrade WebSocket refusé403, persistance après restart et HEALTHCHECK healthy.
Il supprime uniquement les conteneurs/réseau/volume de ce projet, y compris en
cas d'échec. L'image demeure locale pour la revue. Cette preuve de packaging et
de démarrage ne remplace pas les scénarios métier avec de vrais services liés.

Validation réelle le2026-10-17 : Docker29.4.0, application figée au commit
`73f8b8b` (fonctionnalité07 et migration6) avec les fichiers de packaging12,
contexte extrait de Git pour exclure les travaux concurrents. Image locale
`rpg-table:task12-local`, ID
`sha256:de90afe7e2b4711ef7e351dd1de5e56ce42d0d96367db2e4c0cec2306d064b42`.
Construction multi-étapes, configurations Compose base/Traefik et toutes les
sondes ci-dessus PASS ; projet temporaire nettoyé, aucune publication effectuée.

Le runtime final installe aussi l’extra `postgres` (`psycopg[binary]>=3.2,<4`) :
`TABLE_DATABASE_URL=postgresql+psycopg://…` est utilisable sans installer de dépendance
dans le conteneur. Le Compose local conserve SQLite par défaut. Les preuves finales
couvrent la migration, l’écriture et le redémarrage avec les deux moteurs.

Validation reproductible de l’image finale, sans service externe ni credentials
de production (remplacer le tag par celui construit localement) :

```bash
sg docker -c 'python3 scripts/docker-smoke.py --image rpg-table:final-local'
sg docker -c 'python3 scripts/docker-postgres-smoke.py --image rpg-table:final-local'
```

La seconde commande crée un réseau Docker interne sans port exposé, un PostgreSQL17
jetable et un volume privé. Elle vérifie le driver livré, les migrations, un jet
autoritaire et son outbox, puis le même reçu après redémarrage, ainsi que le bundle
React servi et le stockage privé du navigateur. Elle retire ses seules ressources.
Les tests de concurrence et de requêtes JSON sont détaillés dans
[postgres-validation.md](postgres-validation.md).
