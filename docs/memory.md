# Mémoire de campagne, vue du MJ (lot 3, MC-5 et MC-6)

La table affiche la mémoire de campagne au MJ humain et lui permet de la corriger **sans interrompre la partie**. Le hub
(`rpg-hub`, API REST mémoire de la PR #10) reste la seule source de vérité : la table ne stocke rien et ne change aucun
contrat. Elle appelle le hub en service (`hub:read`, `hub:append`) avec `acting_sub` = sujet du MJ ; un non-MJ y reçoit 404.

## Routes (hôte uniquement)

Toutes passent par `Console.host` : un MJ humain de la campagne, jeton `user`. Les joueurs, la TV et le MJ IA reçoivent
403 (404 hors campagne). Aucune n'est exposée en MCP et rien n'est diffusé en WebSocket.

| Route | Relais hub |
|---|---|
| `GET /api/v1/sessions/{id}/console/memory` (`kind`, `status`, `session`, `q`, `corrected`, `include_removed`, `limit`, `offset`) | `GET /campaigns/{id}/memory` |
| `GET …/console/memory/overview` | `GET /campaigns/{id}/memory/overview` |
| `POST …/console/memory` `{operation_id, kind, title, text?, attitude?, subject_ref?, scene_ref?, status?, lang?, session_id?}` | `POST /campaigns/{id}/memory` (`operation_id` rend un nouvel essai idempotent) |
| `PATCH …/console/memory/{entrée}` `{expected_version, …champs, removed?}` | `PATCH /memory/{id}` |

- Seuls les champs envoyés changent ; `removed: true / false` retire ou restaure ; `status: closed / open` clôt ou rouvre.
  Une entrée corrigée est protégée : l'IA ne la réécrit plus (MC-6, appliqué par le hub).
- **Conflit de version** : le hub répond 409. La table renvoie 409 `memory_version_conflict` avec `current`, l'entrée
  à jour relue sur le hub. L'interface la recharge et garde la saisie du MJ dans le formulaire.
- **Hub indisponible** : 503 générique (`service_unavailable`) sans détail du hub. Seul le volet affiche un message ;
  la partie continue, aucune autre route n'en dépend.
- Une entrée d'une autre campagne que celle de la session n'est jamais rendue (503).
- `Hub.request(..., keep=(404, 409, 422))` : statuts du hub rendus tels quels pour ces routes. Les autres appels
  gardent leur 503 générique.

## Interface

Volet repliable « Mémoire de campagne » (privé MJ) dans la vue MJ, quel que soit le mode, y compris dans la console de
l'hôte d'une partie menée par le MJ IA. Il ne lit rien tant qu'il est fermé et ne s'abonne à aucun flux. Il liste par type
(faits, PNJ et attitude, promesses, pistes, lieux visités, lieux ratés, résumés), avec séance et scène d'origine,
ouvert ou clos, et le badge « corrigé par le MJ ». Recherche, type, ouvert / clos, « corrigés », « retirés ». Les
libellés suivent la langue de la table (FR et EN, `frontend/src/components/CampaignMemory.tsx`).

## Vérification

- `tests/test_memoire.py` : faux hub (contrat de rpg-hub#10), vraie `Console.host`. Liste et filtres, ajout idempotent,
  correction avec `expected_version`, clore / rouvrir, retirer / restaurer, 409 avec l'entrée à jour, hub en panne, droits
  par rôle (joueur, TV, MJ IA, hors campagne, sans jeton), aucune diffusion, aucun outil MCP mémoire, statuts de `Hub.request`.
- `tests/test_memoire_browser.py` : parcours à 390 px (marqueur navigateur) et vue du joueur sans volet ni requête.

Non fait : tests contre le vrai hub (rpg-hub#10 n'est pas fusionnée) ; la mémoire n'est pas non plus lue par le MJ IA
via la table (gm-agents passe directement par le hub).
