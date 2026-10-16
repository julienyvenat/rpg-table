# Revue indépendante — tâche 05

Verdict : **PASS**, le 2026-10-16, commits `73ec0bb` et `b17a1ea`.
Reviewer indépendant du développeur. Dépendance de publication media10
acceptée séparément sur `1bc418f`, rapport frère docs/review-10.md.

Carte, grille variable et jetons persistants sont manipulés par les mêmes
commandes versionnées/idempotentes en REST, WS et MCP. Les références sont
vérifiées auprès des vrais fournisseurs, avec campagne/univers/édition,
roster et propriétaire PJ ; aucun résultat privé fournisseur n'est copié dans
une vue joueur. Le proxy d'asset impose un usage visible dans la table, relit
les métadonnées média et borne le fichier, sans transmettre de JWT au client.

Les déplacements joueur exigent son PJ public actuellement assigné ; le MJ
dispose du placement de tous les jetons. Coordonnées et empreintes restent
dans la grille. Conflits et erreurs n'écrivent ni état ni événement partiel.
Le correctif relit le contexte puis les propriétaires après validation des
sources, et contrôle la propriété avant restitution d'un ancien reçu.

Vérification indépendante :

- Tests navigateur, contrats sources et scénario cinq services réels :
  **4 PASS, zéro skip, en43,45s**. Zoom/pan, clavier/drag à390px, texte échappé,
  sources réelles hub/rules/characters/codex/media, carte PNG publiée et
  dépubliée par la vraie API media sans SQL revealed.
- Tests battlemap après le correctif commité : **6 PASS en12,65s**,
  dont changements d'assignation pendant les lectures et avant retry,
  omission/null, autorisations et reçus.
- Scénario réel : secrets absents des vues/live/replay, déplacement propriétaire,
  refus PNJ/jeton caché, concurrence avec un seul gagnant, état et reçu
  restaurés après redémarrage, dépublication et retrait du roster refusés.
- `git show --check b17a1ea` PASS, arbre propre avant rapport. Le commit initial
  porte une ligne blanche finale supplémentaire dans un support de test,
  sans effet fonctionnel. Validation développeur : 75 PASS hors scénario réel.

Limites : le composant navigateur émet des intentions et attend la confirmation ;
le front authentifié et le SSO restent au ticket10. La preuve de création PJ
utilise encore une association administrative de campagne dans le seed, décrite
par le harness ; elle ne prouve pas le futur parcours produit d'association.
Cette dépendance sera traitée avant UI/final13. Les budgets/initiative combat
relèvent du ticket06 ; les mouvements joueur en combat sont refusés jusque-là.
Aucune de ces limites ne masque un contournement des droits dans la livraison05.
