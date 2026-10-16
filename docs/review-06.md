# Revue indépendante et conception — tâche 06

Verdict backend/conception : **PASS** sur `0aba35c`, le 2026-10-16.
Verdict complet06 : **PASS** après acceptation de characters14 corrigé
`99046f2` ; dépendance hub13 `ec6e776` déjà acceptée.
Reviewer indépendant du développeur, assurant aussi la revue de conception.

Les initiatives d20 sont tirées seulement après validation de tous les bonus
et vitesses issus des sources autoritaires. Dés, séquences, état et outbox
partagent la transaction ; rollback ou retry n'exposent ni second tirage ni
état partiel. Tri total/bonus/id, round, prochain actif, retrait et fin sont
cohérents. Les labels naturel20/1 ne deviennent pas des succès/échecs
automatiques d'initiative.

Le déplacement cumule les distances Chebyshev du tour en pieds, avec conversion
exacte des cases en mètres ; la vitesse est relue avant chaque mouvement.
Joueur limité au PJ public assigné et actif, vitesse nulle sans pas gratuit,
dépassement refusé. Placement MJ hors budget explicitement marqué ; budget
remis à zéro au nouveau tour. Les positions et la carte restent après la fin.
Une absence du roster conserve l'identité du jeton sans conserver un droit
de mouvement ; le MJ peut avancer/finir malgré la déconnexion.

Les initiatives des jetons cachés sont absentes des vues joueur, historique,
totaux et journal visible. L'actif caché devient null et son budget est masqué.
Les choix de fiche, références de stat-block privées et catalogues détaillés
restent MJ ; seuls édition et éléments légaux de provenance sont publics.
Le remplacement complet d'état ne peut forger le combat. La migration5 conserve
carte/jetons/historique et empreintes existantes, en retirant la phase combat
ancienne dépourvue d'autorité d'initiative.

Vérification indépendante : `pytest -q tests/test_combat.py
tests/test_combat_real.py` : **12 PASS, zéro skip, en50,35s**. Tri/égalité,
round/retrait, budgets ft/m, provenance/projection, source manquante avant RNG,
rollback, revalidation du MJ exclu, joueur absent et migration. Le scénario
réel utilise hub/characters/codex/rules/media et journal : PJ et PNJ résolus,
reprise sans nouveau jet, budgets, secrets et conservation des UUID du journal.
`git show --check 0aba35c` PASS et code committé. Validation développeur :
88 PASS hors scénarios réels, puis deux scénarios réels PASS.

Limites de mécanique explicites : couverture du snapshot characters13,
pas de Dash/réactions/pathfinding ni résolution PV/conditions dans table.
La preuve de campagne utilise désormais les vraies routes de characters14 ;
son finding de revalidation cible a été corrigé avant le done06. Le budget
de renouvellement des jetons hub14 est une dépendance opérationnelle séparée
à valider avant jeu continu/UI/final13.

Clôture : correctif characters14 relu indépendamment, **11 tests dédiés PASS
zéro skip en39,93s**, dont le vrai cycle sans seed. Revue complète/conception06
confirmée ; ticket done. Le quota opérationnel hub14 demeure suivi séparément
avant jeu continu et validation UI/finale.
