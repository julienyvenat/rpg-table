# rpg-table

[![tests](https://github.com/julienyvenat/rpg-table/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/julienyvenat/rpg-table/actions/workflows/tests.yml) [![verifications](https://github.com/julienyvenat/rpg-table/actions/workflows/verifications.yml/badge.svg?branch=main)](https://github.com/julienyvenat/rpg-table/actions/workflows/verifications.yml)

Service de la plateforme JDR (dossier racine `/home/julieny/rpg-platform`). Spec : [docs/spec-v1.md](docs/spec-v1.md).

## Installation

```sh
python3.12 -m venv .venv      # 3.11 au minimum
.venv/bin/pip install -e ".[dev]"
echo "1cba45d139ae7a4abb571dd66b20755260de1303f5260f0f0e3c799684e835b1  vendor/rpg_kit-0.1.1-py3-none-any.whl" | sha256sum -c -
.venv/bin/pip install --no-index --no-deps --force-reinstall vendor/rpg_kit-0.1.1-py3-none-any.whl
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

Battlemap, sources et déplacements : [docs/battlemap.md](docs/battlemap.md). Murs et vision par personnage :
[docs/vision.md](docs/vision.md).
Composant de carte testé à390px avec Chromium (`playwright install chromium`).

Combat, initiative et budgets de déplacement : [docs/combat.md](docs/combat.md).

Mise en scène « jeu vidéo » (initiative, dés, récit, brouillard) : [docs/game-feel.md](docs/game-feel.md).
Bulles d'aide de la première séance et lien « Comment jouer » : [docs/help-tips.md](docs/help-tips.md).

Pont MJ IA, file persistante, annulation et reprise : [docs/agents.md](docs/agents.md).

Mode MJ humain, narration officielle et conseils privés : [docs/human-gm.md](docs/human-gm.md).

Images et voix en jeu, publication MJ et consentement : [docs/media.md](docs/media.md).

Contrats REST et MCP HTTP/stdio : [docs/api-mcp.md](docs/api-mcp.md).

Modes narration/exploration/combat, écrans joueur/TV/MJ, rattachement de la télé par code, brouillard et visibilité : [docs/modes.md](docs/modes.md).

Pupitre d'ambiance (musique, bruitages, fondus, trois curseurs, ducking, pupitre du MJ) : [docs/ambiance.md](docs/ambiance.md).

Pause, reprise et fin de session, sauvegarde/restauration : [docs/session-lifecycle.md](docs/session-lifecycle.md).

Zones d'effet (« Voir la carte », pavé tactile, créatures touchées, correction du MJ) : [docs/zones.md](docs/zones.md).
Mesure des distances (outil « Mesurer », règle multi-segments, partage sur la télé) : [docs/measures.md](docs/measures.md).
Dessin et pointeur partagé (pointeur animé, dessin en direct, couleur par joueur, éphémères et épinglés) : [docs/drawing.md](docs/drawing.md).

Effets visuels de combat, licence des ressources (JB2A gratuit en CC BY-NC-SA 4.0, PixiJS v8 en MIT) et choix des bibliothèques : [docs/visual-effects-assets.md](docs/visual-effects-assets.md) ; Effekseer comparé à JB2A, JB2A reste : [docs/effets-comparaison.md](docs/effets-comparaison.md).
Moteur d'effets PixiJS et familles d'effets déclenchées par le moteur de règles (lot 2, événement `fx.played`), réglages du MJ et animations réduites (lot 5) : [docs/visual-effects.md](docs/visual-effects.md).
Messages d’erreur guidés (catalogue FR/EN, deux registres, boutons de l’hôte) : [docs/guided-messages.md](docs/guided-messages.md).
