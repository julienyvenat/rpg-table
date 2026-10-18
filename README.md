# rpg-table

Service de la plateforme JDR (dossier racine `/home/julieny/rpg-platform`). Spec : [docs/spec-v1.md](docs/spec-v1.md).

## Installation

```sh
python3.10 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
.venv/bin/rpg-table serve      # http://127.0.0.1:8000 : /healthz, /api/docs, /mcp
.venv/bin/rpg-table mcp        # MCP en stdio
```

Salles, JWT du hub et chat persistant : [guide backend](docs/rooms.md).
Tests avec le vrai hub local : disposer de `../rpg-hub` et `../rpg-kit`, installer
`.venv/bin/pip install -e '.[dev,integration]' -e ../rpg-kit`, puis exécuter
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
