# Preuves finales de validation table

Code fonctionnel figé : `51674d0` (18 octobre 2026), avec `273a251`
(driver PostgreSQL et délais bornés), `a536c94` (reprise de liaison) et
`8a8c78f` (parité des reçus hors livraison asynchrone).
Les commits de rapports ultérieurs ne modifient pas ce runtime.

## Résultats et provenance

| Validation | Résultat | Preuve conservée |
| --- | --- | --- |
| Socle complet hors scénarios HTTP/navigateur lourds, base `a536c94` | 195 PASS, 6 skips PostgreSQL explicites, 220,53 s | [JUnit](proofs/13/core.xml) |
| Dernière barrière `51674d0`, reprise/création et client borné | 40 PASS, aucun skip, 7,03 s | [JUnit](proofs/13/recovery.xml) |
| Reviewer indépendant `51674d0`, REST/MCP, vrai stdio, reprise/client et reproduction de révocation | 50 PASS, aucun skip, 36,50 s | [JUnit](proofs/13/independent-review.xml) |
| PostgreSQL17.11 réel : migrations, concurrence, reçus/outbox, redémarrage et requêtes JSON | 6 PASS, aucun skip, 3,40 s | [Journal](proofs/13/postgres-source.txt) |
| Vraie chaîne actions IA/SSE, dés/effets, annulation et journal | 1 PASS, aucun skip, 91,08 s | [JUnit](proofs/13/agents-real.xml) |
| Image finale : SQLite, assets identiques au dépôt, runtime/permissions, refus anonymes REST/MCP/WS et redémarrage | PASS | [Journal](proofs/13/docker-sqlite.txt) |
| Même image : driver PostgreSQL livré, schéma6, écriture/outbox, reçu stable après redémarrage et bundle HTTP | PASS | [Journal](proofs/13/docker-postgres.txt) |

Les six skips du socle ne constituent pas une preuve PostgreSQL : ils sont
remplacés par les six tests réellement exécutés sur le serveur jetable.
Le socle avait été lancé avant le dernier correctif de barrière ; les tests
ciblés et le reviewer vérifient ce correctif sur `51674d0`.

Une première suite large donnait 189 PASS et un échec d'attente du scénario
IA après35secondes, alors que l'action était encore en cours. La relance
isolée a réussi sans changement métier ; l'attente du test a été portée à90s,
dans le budget serveur inchangé de120s. Le test MCP comparait également un
statut de livraison susceptible de passer de pending à sent entre deux appels ;
le reçu métier complet reste comparé et les statuts de livraison sont vérifiés.
Ces écarts sont documentés, sans les présenter comme une première suite verte.
Les scénarios HTTP battlemap/combat/MJhumain/média et le navigateur de carte
avaient réussi dans cette suite ; les revues05–09 conservent leurs preuves.

## Deux parcours navigateur sur le code final

`51674d0` : **2 PASS, aucun skip, 157,00 s**, via vrais Hub/SSO doublePKCE,
présence, HTTP/WS et services métier. [JUnit conservé](proofs/13/browsers.xml).

- MJ humain et deux joueurs, Chromium390px : carte/déplacements/chat/dés,
  narration officielle, secrets, conseil privé, image, consentement audio sans
  autoplay, replay, logout/expiration et console propre.
  [Capture joueur](proofs/13/human-player-390.png).
- MJ IA et joueur : déclenchement UI, deux destinataires du même événement,
  un jet/effet/narration, un emplacement de sort consommé, attributions,
  langue anglaise et recharge sans deuxième tour ni mutation.
  [Capture joueur](proofs/13/ai-player-390.png).

```bash
.venv/bin/pytest -q tests/test_play_browser_real.py tests/test_play_ai_real.py
npm --prefix frontend run build
```

## Image scellée

Tag local `rpg-table:final-local`, construit depuis le code `51674d0` :

```
sha256:7d5a41ef9e96252d689a0f21dbcb9c4a40f02ffbc22a8fd1b61aa02c7da94005
```

Les deux scripts vérifient cette même image. Les conteneurs, volumes et réseaux
jetables de validation ont été supprimés ; aucun déploiement public n'est inclus.
Les commandes reproductibles figurent dans [docker.md](docker.md) et
[postgres-validation.md](postgres-validation.md).

## Reproduction du socle

```bash
.venv/bin/pytest -q \
  --ignore=tests/test_agents_real.py \
  --ignore=tests/test_battlemap_real.py \
  --ignore=tests/test_combat_real.py \
  --ignore=tests/test_human_real.py \
  --ignore=tests/test_media_events_real.py \
  --ignore=tests/test_play_ai_real.py \
  --ignore=tests/test_play_browser_real.py \
  --ignore=tests/test_battlemap_browser.py
.venv/bin/pytest -q tests/test_agent_setup_recovery.py tests/test_agent_client.py
.venv/bin/python tests/support/postgres_proof.py
```

Les services, authentifications, transports, autorisations et mutations sont
réels dans les scénarios d'intégration. Les réponses LLM, images et fichiers
audio utilisent des fournisseurs scriptés : ces preuves ne mesurent ni un
modèle payant en direct, ni la qualité d'une voix parlée, ni un déploiement HTTPS.
