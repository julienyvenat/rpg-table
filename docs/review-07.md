# Revue indépendante07 — pont MJ IA

Commits examinés : `73f8b8b`, `463a465`, `795523e`, `867da0a`. **PASS fonctionnel et sécurité** après correction des trois P2 reproduits indépendamment.

## Corrections vérifiées

- L’UUID d’opération d’un joueur, localement lié à son sujet, ne collisionne plus avec celui d’un autre joueur dans la session gm globale. POST et tous les lookups/reprises utilisent un UUID distant stable dérivé de l’action persistée.
- La création et la synchronisation distante ont aussi un namespace session/acteur/commande ; réutiliser un UUID client dans une autre salle ne bloque plus son lien. Le reçu client conserve son UUID local.
- Un lookup running avec UUID mais sans premier événement persiste désormais gm_turn_id ; l’annulation et le délai peuvent atteindre ce tour connu. Un autre UUID de tour pour la même action est refusé. Aucune reprise n’envoie de nouveau POST d’action.

Ces trois probes `tests/test_review07.py` ont d’abord échoué, puis passent inchangées après les correctifs.

## Vérifications

- Relecture FIFO SQL et contraintes, limites20/salle2/sujet et16workers, délais/préautorisation humaine courante, création MJ explicite, origine/token machine fixes, parsing SSE et tailles bornés, mapping d’opérations et reçus persistants.
- Reprise des running en uncertain, file bloquée sur issue distante inconnue, réconciliation autorisée sans relancer les effets. Annulation persistante et effet déjà confirmé conservé ; absence de reçu ne prouve aucun rollback.
- Projections privé/public cohérentes direct/replay/journal et totaux filtrés ; reçus de fiche et propositions restent MJ, erreurs publiques génériques. Les dés table ne sont ni rediffusés ni journalisés deux fois ; la table ne réapplique aucun effet gm.
- Exécution indépendante sur867da0a : `tests/test_review07.py tests/test_agents.py tests/test_agent_client.py` **42PASS en6,50s**. `git diff --check` PASS.
- Preuve réelle fournie par le développeur : `tests/test_agents_real.py` **1PASS sans skip en100,36s** sur463a465 avec gm18 accepté. Vrais services, runtime unique tableHTTP/WS/MCP, LLM et génération de bytes image scriptés ; proxy roster MJ, SSE coupé/réconcilié sans second tour, dés/effets/narration/journal uniques, annulation après soin conservé et reprise WS. Les correctifs ultérieurs setup/lookup vide sont couverts par les probes indépendantes ci-dessus ; cette preuve n’est pas présentée comme exécutée sur867da0a.

Dépendances gm17 et gm18 acceptées indépendamment (44fdafa/dd76461 ; rapports529b5ab/4febad0), hub14 accepté. Une instance active reste requise. Le backend07 est livré ; mode humain08, interfaceSSO10, API/MCPfinale11 et partie finale13 restent distincts. L’image12 figée73f8b8b devra être reconstruite sur le code final.
