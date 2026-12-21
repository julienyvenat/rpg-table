# Effets visuels de combat : licence des ressources et choix des bibliothèques (lot 0)

Source : CDC « Effets visuels de combat » v1.0, validé le 02/12/2026, exigences EV-1 et EV-2, critère d'acceptation 4
(« licence des ressources vérifiée et documentée »). Vérification faite le 03/12/2026 sur les sources primaires citées
plus bas. Ce document précède tout développement des effets (lot 2).

## Verdict

| Ressource | Licence | Usage par JDR 4.0 |
| --- | --- | --- |
| **JB2A, contenu gratuit** (« Jules and Ben's Animated Assets – Free Content », v0.9.5 du 30/11/2026) | **CC BY-NC-SA 4.0** | **Compatible**, sous conditions (voir plus bas) : plateforme privée, non commerciale, auto-hébergée |
| JB2A, contenu Patreon (payant) | Conditions non publiques (pages Patreon inaccessibles sans compte) | **Exclu** de la v1 |
| **PixiJS** v8 (8.23.0) | MIT | Compatible, sans condition autre que la mention de la licence MIT |
| Particules : `ParticleContainer` / `Particle` intégrés à PixiJS v8 | MIT (PixiJS) | Retenu |
| `@pixi/particle-emitter` 5.0.10 | MIT | **Écarté** : il exige `@pixi/core >=6.0.4 <8.0.0`, donc pas PixiJS v8 |

La licence de JB2A est donc compatible. Le **repli** prévu par EV-2 (particules PixiJS seules) n'est pas nécessaire en v1.
Il reste le comportement normal :

- pour un effet qui n'a pas d'animation JB2A ;
- sur un appareil qui ne lit pas la vidéo transparente (voir « Lecture sur iPhone et Safari ») ;
- si JDR 4.0 devenait un jour commercial (voir « Conditions »).

## JB2A : ce qui a été vérifié

- **Licence.** Le dépôt officiel du module gratuit déclare CC BY-NC-SA 4.0 à trois endroits :
  - `module.json` : `"license": "https://creativecommons.org/licenses/by-nc-sa/4.0/"` ;
  - `License.txt` ;
  - le README : « This work is licensed under a Creative Commons Attribution-NonCommercial-ShareAlike 4.0
    International License ».

  Dépôt : <https://github.com/Jules-Bens-Aa/JB2A_DnD5e>. Version vérifiée : 0.9.5, auteurs « Jules » et « Ben »
  (<https://www.patreon.com/JB2A>).
- **Usage hors de Foundry VTT.** Aucune clause ne réserve les animations à Foundry, n'interdit d'extraire les fichiers
  ou de les héberger. La documentation de JB2A s'adresse même aux autres VTT : « This folder contains all of our
  animations in webm format. This is all you need for other Virtual Tabletops »
  (<https://jules-bens-aa.github.io/jb2a-wiki/getting-started/jb2a-other-vtts/>).
- **Contenu.** Environ 2 140 animations `.webm` et 1 360 images `.webp`, soit 1,67 Go pour l'archive complète. La plupart
  sont en une seule couleur, comme le précise la page du module : « one version of almost every asset in the Patreon
  module, usually in a single color » (<https://foundryvtt.com/packages/JB2A_DnD5e>). Les formats vont de 200 × 200 à
  800 × 800 px ; les effets à distance (rayons, projectiles) sont longs, jusqu'à 2800 × 400.
- **Codec.** Vidéo WebM avec transparence (alpha), en VP8 ou VP9 selon les fichiers.

## Conditions à respecter (CC BY-NC-SA 4.0)

1. **Attribution (BY).** Afficher le crédit ci-dessous partout où les animations sont servies : écran « Crédits » de la
   table (lot 2), ce document et un fichier `LICENSE-JB2A.txt` posé à côté des fichiers. JB2A n'impose pas de
   formulation ; celle-ci suit l'article 3(a)(1) de la licence (auteur, licence, lien, modification) :

   > Animations : JB2A – Jules & Ben's Animated Assets (contenu gratuit),
   > <https://github.com/Jules-Bens-Aa/JB2A_DnD5e>, sous licence CC BY-NC-SA 4.0
   > (<https://creativecommons.org/licenses/by-nc-sa/4.0/>). [Modifiées : ré-encodées / recadrées — seulement si c'est le cas.]

2. **Pas d'usage commercial (NC).** Pas d'abonnement, pas de vente d'accès, pas de publicité sur une page qui affiche
   ces animations. Si JDR 4.0 devenait commercial, les animations JB2A devraient être retirées. La table passerait
   alors aux particules seules, sans autre changement : c'est précisément le repli d'EV-2.
3. **Partage dans les mêmes conditions (SA).** Un fichier JB2A modifié (ré-encodé, recadré, recoloré, mis en planche de
   sprites) reste sous CC BY-NC-SA 4.0 et doit être marqué « modifié ». Le **code** de la plateforme n'est pas touché :
   il ne fait qu'afficher les fichiers.
4. **Aucune caution.** Ne pas laisser croire que JB2A soutient JDR 4.0 (article 2(a)(6) de la licence).
5. **Contenu gratuit seulement.** Ne pas mélanger de fichiers du Patreon : leurs conditions ne sont pas publiques.

Recolorer un effet selon l'univers (EV-10) se fait au rendu, par un filtre ou une teinte PixiJS, sans modifier ni
redistribuer le fichier. Si un jour on publie des fichiers recolorés, la condition 3 s'applique.

## Choix des bibliothèques (pour le lot 2)

Mis en œuvre au lot 2 : [visual-effects.md](visual-effects.md) (sélection de 20 clips dans `rpg_table/static/fx/jb2a/`,
crédit dans le menu « Effets » et dans `LICENSE-JB2A.txt`).

- **Rendu : PixiJS v8** (MIT), en calque au-dessus de la battlemap actuelle (`static/battlemap.js`). Le calque ne capte
  aucun clic, et la table ne dépend de lui pour rien : un effet en erreur est ignoré (§7 du CDC).
- **Animations : JB2A gratuit**, en lecture vidéo comme texture PixiJS (`VideoSource`). On ne prend qu'une **sélection**
  d'effets (une ou deux variantes par famille et par thème), pas l'archive de 1,67 Go. La table la sert elle-même,
  avec son fichier de licence.
- **Particules : `ParticleContainer` et `Particle` de PixiJS v8**, avec un petit émetteur maison (une seule texture par
  conteneur), sans dépendance ajoutée. La documentation de PixiJS dit de l'API « stable but experimental »
  (<https://pixijs.com/8.x/guides/components/scene-objects/particle-container>). Si l'émetteur maison devient trop
  lourd, le fork `@spd789562/particle-emitter` 1.0.2 (MIT, `pixi.js ^8.11.0`) est l'alternative à évaluer.
- **Thème et famille** de chaque effet : rpg-codex (`POST /universes/{slug}/visual-effects/resolve`, lot 1), à partir
  des événements de rpg-rules (`events[]`, lot 1).

### Lecture sur iPhone et Safari

Safari lit le VP9, mais pas le VP9 avec transparence (<https://jakearchibald.com/2024/video-with-transparency/>). La
lecture du VP8 avec transparence n'a pas été vérifiée. Choix pour la v1 :

- la télé et les PC (Chromium, Firefox) jouent JB2A ;
- sur iPhone et Safari, ou sur un appareil lent, la table joue les **particules** de la même famille et du même thème.

Cela rejoint l'exigence de performance du CDC (« effets allégés sur appareil lent »). Ré-encoder en HEVC avec alpha
reste possible plus tard, avec les fichiers marqués « modifiés » (condition 3).

## Effekseer (EV-2b, v1.1 du CDC)

Prototype et comparaison avec JB2A sur trois effets (rendu sur la télé, fluidité, licence) :
[effets-comparaison.md](effets-comparaison.md). JB2A reste la bibliothèque des effets ; Effekseer (runtime MIT, exemples
CC0) serait le premier remplaçant à étudier si la licence de JB2A ne convenait plus.

## Ressources libres de repli (non retenues en v1)

Si JB2A ne convenait plus :

- Kenney « Particle Pack », CC0, 80 textures (<https://kenney.nl/assets/particle-pack>) ;
- sur OpenGameArt, des lots CC0 : « More Explosions », « Fire Wrath – Magic Effect », « Lots of game effects ».

Vérifier la licence page par page sur OpenGameArt : certains lots semblables sont en CC-BY 3.0, pas en CC0.

## Non vérifié

- Le texte des conditions du Patreon de JB2A (pages en 403) : sans effet, puisque ce contenu est exclu.
- Une éventuelle politique de JB2A sur l'usage de son nom : on se limite donc à la mention du crédit.
- La lecture effective du WebM avec transparence par PixiJS v8 sur la télé : à mesurer au lot 2, avec les images par
  seconde (§13 du CDC).
