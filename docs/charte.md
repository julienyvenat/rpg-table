# Charte JDR 4.0 (CDC « Direction artistique », lot 0)

La charte est commune à tous les écrans et à tous les modes. Elle tient dans `frontend/src/charte.css`, copié **à l'identique** dans rpg-hub (`frontend/src/charte.css`) et rpg-characters (`rpg_characters/web/static/charte.css`) : toute modification se fait dans les trois dépôts.

Planche de référence des composants : `/static/charte.html` (à comparer aux captures du Vault, `My Work/Projects/JDR 4.0/assets/direction-artistique/`).

## Jetons

| Jeton | Valeur | Exigence |
|---|---|---|
| `--da-bg` / `--da-surface` / `--da-surface-2` / `--da-line` | `#16161a` / `#1f1f25` / `#29292f` / `#3a3944` | DA-1 fond anthracite |
| `--da-text` / `--da-muted` | `#ecebf1` / `#a3a2ad` | DA-1 texte blanc cassé |
| `--da-gold` / `--da-gold-strong` / `--da-on-gold` | `#d4af64` / `#e9c983` / `#16161a` | DA-2 or, accent unique |
| `--da-danger` | `#e5675a` | DA-5 ennemi, danger |
| `--da-move` | `#5fc98a` | DA-5 déplacement, PV, réussite |
| `--da-bonus` / `--da-reaction` | `#4cc9e0` / `#e070c8` | DA-5 action bonus, réaction |
| `--da-private` / `--da-private-bg` | `#b99cff` / `#261d3a` | DA-5 privé (PI-6) |
| `--da-font-title` / `--da-font-story` / `--da-font-ui` | Cinzel / Spectral / Geist | DA-3 |
| `--da-touch` | `44px` | DA-7 zones tactiles |

Chaque couleur de texte garde un contraste d'au moins 4,5:1 sur `--da-bg` et `--da-surface` (vérifié par `tests/test_charte.py`).

**Plus de couleur par mode (DA-2b, remplace PI-5)** : narration, exploration et combat utilisent l'or. Le mode se reconnaît à l'indicateur `ModePill` (icône dans un hexagone + nom, en or). Le rouge et le vert ne portent que du sens (danger, PV / réussite), jamais un mode.

## Composants

| Classe | Rôle |
|---|---|
| `.da-title`, `.da-story`, `.da-aloud`, `.da-label` | titres Cinzel ; narration Spectral ; texte lu à voix haute (italique) ; libellés Geist en capitales espacées |
| `.da-button` (+ `.da-primary`, `.da-danger`, `.da-hex`) | bouton à contour or ; plein ; danger ; hexagonal (« Fin du tour », CB-DA-6) |
| `.da-hex-frame` (+ `.da-filled`, `--da-size`) | cadre hexagonal (icônes, personnage actif) ; accepte une `<img>` |
| `.da-diamond` (+ `.da-used`) | losange (lieux d'intérêt, ressources d'action) ; grisé une fois utilisé |
| `.da-bonus-edge`, `.da-reaction-edge`, `.da-danger-edge`, `.da-move-edge`, `.da-private-edge` | couleur de sens du liseré d'un hexagone ou d'un losange |
| `.da-chip` (+ `.da-on`, `.da-danger`, `.da-move`, `.da-bonus`, `.da-reaction`, `.da-private`) | puces |
| `.da-tabs` | onglets ; l'onglet courant (`aria-selected`, `aria-current` ou `.da-current`) est souligné d'or |
| `.da-mode`, `.da-mode-name` | indicateur de mode en or |
| `.da-card` (+ `.da-active`) | carte / panneau ; liseré or pour l'élément actif |

## Polices et licences

Cinzel, Spectral et Geist sont auto-hébergées (sous-ensemble latin en WOFF2, Fontsource 5.3.0) : aucun appel à un service externe. Les trois sont sous **SIL Open Font License 1.1**, sans « Reserved Font Name » ; les licences sont livrées avec les fichiers (`rpg_table/static/play/fonts/OFL-*.txt`, voir `frontend/src/fonts/README.md`). L'OFL permet l'usage, l'intégration et la redistribution, y compris commerciale, tant que la licence accompagne les polices et qu'elles ne sont pas vendues seules.

## Hors lot 0

Le rendu de la battlemap (`static/battlemap.js` : fond, grille, jetons) est livré au lot 3 (voir [battlemap](battlemap.md) et [combat](combat.md)) ; la carte d'exploration du lot 2 (voir [modes.md](modes.md#carte-dexploration-cdc-direction-artistique-lot-2))  ; les nuages du lot 4 (nuages volumétriques, hexagones fins en bord de zone découverte, trait de ligne de vue, nuages du MJ désactivables pour la session), sur le rendu du lot 7 du CDC Murs, portes, vision et éclairage : voir [vision.md](vision.md#rendu-lot-7-mv-11-mv-13-mv-28--da-lot-4-ex-da-3-ex-da-3b-ex-da-5-cb-da-1).
