# Revue indépendante — tâche 01

Verdict : **PASS documentaire**, le 2026-10-15, par l'agent Architecte/reviewer
indépendant du développeur. Révision examinée : `858194d`, incluant `a19cfed`
et `2a70740`. Aucun fonctionnement applicatif nouveau déclaré livré.

Les cinq exigences sont satisfaites : spécification métier et données,
REST/MCP/façades/phases, protocole WS versionné avec erreurs et reconnexion,
alignement des conventions et identité, questions et dépendances explicites.
La cible couvre l'objectif de table persistante, dés, battlemap, combat,
MJ IA/humain, médias, React et Docker.

Contrôles effectués contre les contrats communs et le code réel du hub :

- `identity/issuer.py` : scopes table `read/write/state` et hub `append` ;
  les actions MJ exigent aussi le rôle courant.
- `api/views.py`, `api/projections.py` et `api/campaigns.py` : `gm_type`
  `human/ai`, campagne `campaign/<uuid>`, session `session/<uuid>`, univers
  `codex:universe/<slug>` et références characters canoniques.
- Contrat d'identité et `scripts/dev-identity.py` : issuer dev
  `urn:rpg:dev:local`, validation RS256, audience dédiée et appartenance actuelle.
- `api/sessions.py` : présence réservée aux humains `hub:state`, contexte
  paginé ; ces limites sont désormais explicitement documentées.
- Journal hub : service table alloué MJ, UUID idempotent, visibilité,
  limites de contenu et outbox cohérents avec le contrat existant.

Vérification : `.venv/bin/pytest -q` **3 PASS** (tests du socle uniquement) ;
`git show --check a19cfed` et `git show --check 858194d` PASS.
Les livrables relus sont committés, espace de travail propre avant rapport.

Réserves pour la réalisation, sans bloquer le contrat documentaire :

- Prouver le renouvellement de présence humaine hub après lancement SSO
  table ; son JWT audience table et le jeton machine ne peuvent appeler
  cette route. Consigner tout obstacle reproduit dans les tickets 02/10.
- Parcourir les pages du contexte hub pour rechercher une assignation.
- Prouver les intégrations réelles déjà listées : allocation des clients,
  projection joueur codex, rattachement PJ et outil de dé distant gm-agents.
  Aucun double de test ne remplace ces preuves de livraison.

Ces réserves sont des obligations des tâches suivantes ; elles ne constituent
ni un PASS sécurité de l'implémentation future ni un PASS bout en bout.
