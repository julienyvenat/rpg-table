# rpg-table

Service de la plateforme JDR (dossier racine `/home/julieny/rpg-platform`). Spec : [docs/spec-v1.md](docs/spec-v1.md).

## Installation

```sh
python3.10 -m venv .venv
.venv/bin/pip install -e ".[dev]"
echo "f61960b7f0393721087d67074f41002c3f7770ec6dee3490384002ec7b16dfc9  vendor/rpg_kit-0.1.0-py3-none-any.whl" | sha256sum -c -
.venv/bin/pip install --no-index --no-deps --force-reinstall vendor/rpg_kit-0.1.0-py3-none-any.whl
.venv/bin/pytest
.venv/bin/rpg-table serve      # http://127.0.0.1:8000 : /healthz, /api/docs, /mcp
.venv/bin/rpg-table mcp        # MCP en stdio
```

rpg-kit (vérification d'identité partagée, `../rpg-kit`) vient **uniquement** de la roue vendue `vendor/`, épinglée par
sha256 et installée par son chemin exact : il n'est déclaré dans aucune dépendance résolvable (le nom `rpg-kit` est libre
sur PyPI). Mise à jour : `../rpg-kit/scripts/vendor.sh .` puis reporter le nouveau sha256 ici, dans le `Dockerfile` et dans
`tests/test_rpg_kit_origin.py`. Vérification JWT, cache JWKS (TTL strict 300 s, 1 téléchargement / 30 s, fichier JWKS refusé
hors développement), contrôle d'appartenance au hub (`identity/check`) et lecture des fichiers de secret/jeton (dossier non
modifiable par d'autres, fichier 600, taille bornée) passent par rpg-kit.

Salles, JWT du hub et chat persistant : [guide backend](docs/rooms.md).
Tests avec le vrai hub local : disposer de `../rpg-hub` et `../rpg-kit`, installer
`.venv/bin/pip install -e '.[dev,integration]'` (rpg-kit : roue vendue, ci-dessus), puis exécuter
`.venv/bin/pytest -q`.

Dés REST/WS/MCP : [docs/dice.md](docs/dice.md). Le MCP stdio transmet les appels
au serveur HTTP configuré par `TABLE_SERVICE_ORIGIN` ; lancer ce serveur pour jouer.

Battlemap, sources et déplacements : [docs/battlemap.md](docs/battlemap.md).
Composant de carte testé à390px avec Chromium (`playwright install chromium`).

Combat, initiative et budgets de déplacement : [docs/combat.md](docs/combat.md).

Pont MJ IA, file persistante, annulation et reprise : [docs/agents.md](docs/agents.md).

Mode MJ humain, narration officielle et conseils privés : [docs/human-gm.md](docs/human-gm.md).

Images et voix en jeu, publication MJ et consentement : [docs/media.md](docs/media.md).

Contrats REST et MCP HTTP/stdio : [docs/api-mcp.md](docs/api-mcp.md).
