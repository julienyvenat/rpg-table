# Dés autoritaires — backend 04

POST `/api/v1/sessions/{uuid}/rolls`, commande WS `roll.request` et outil MCP
`roll` utilisent exactement le même service authentifié. Entrée : operation_id
UUID, expression<=128 caractères, visibility public/gm, reason<=200 et lang
en/fr (défaut en). Scope table:state ; un jet secret exige aussi table:write
et le rôle MJ actuel de la campagne. Aucune graine ou valeur de dé cliente.

Notation : termes signés NdM ou entiers, au moins un dé, N1..100, faces2..1000,
100 dés et20 termes au total, modificateur absolu<=10000. Exemple d20+1d4-2.
Les espaces simples et la casse sont normalisés ; une syntaxe non consommée
entièrement est refusée. Suffixe adv/dis seulement sur 1d20 avec au plus un
modificateur entier : deux d20 bruts, meilleur/pire gardé, bonus une fois.
Les dés négatifs conservent les résultats bruts positifs et leurs contributions
signées dans kept et les termes. Aucun eval. Tirages secrets.randbelow.

Résultat : roll_id canonique roll/<uuid>, expression normalisée, terms, dice,
kept, modifier, total, mode, natural/crit pour un d20 simple, reason, auteur
serveur, visibilité, opération, event_id et seq. Même opération/sujet/session
et même commande normalisée rendent le reçu existant, jamais un nouveau jet ;
autre contenu ou collision avec chat/état =>409. Une seule transaction écrit
le résultat, séquence et outbox avant diffusion. Migration4 ajoute rollrecord
sans altérer chat/état. GET `/rolls` et `/events` filtrent les secrets en SQL
avant total et pagination. Tri seq/id, limit1..200 défaut50, offset>=0.

Les jets secrets ne sont ni mis en file de sortie d'un joueur, ni émis après
réautorisation, ni repris dans son historique. L'outbox écrit une seule entrée
hub de type roll avec même UUID et visibilité public/gm ; le jet est donc déjà
journalisé par table, son consommateur ne doit pas le journaliser une seconde
fois. La relecture d'un reçu exige à nouveau les droits courants.

Vrais dés (lot 2 JDR 4.0, FP-8) : champ facultatif `entered`, faces lues par le
joueur dans l'ordre des dés de l'expression (deux d20 pour adv/dis), chacune
entre 1 et le nombre de faces du dé ; nombre de faces exact sinon 422. Le serveur
analyse toujours l'expression et ajoute lui-même les modificateurs ; le résultat
porte `source: manual` (sinon `server`). `entered` entre dans l'empreinte de la
commande (autres faces sous la même opération => 409) ; un jet serveur garde
l'empreinte d'avant ce champ. Outil MCP `roll` : même paramètre `entered`.

Jets au vrai dé du moteur de règles (Jets en un clic, lot 4, JU-16/JU-17) : un test de d20 que rpg-rules règle avec les
dés tapés par le joueur (`POST /resolve`, `dice: manual`) laisse un jet de la table, comme un jet au dé de la table :
même `roll.result` (source `manual`, dés, dé gardé, bonus, total), même entrée de journal de type `roll`, même
filtrage (un jet secret du MJ n'arrive ni à la télé ni à un joueur). Il est enregistré sous l'opération
`uuid5(operation de la résolution, "typed:<id du jet>")` : rejouer la résolution ne le double pas. Un jet que la table
ne sait pas relire (dés inattendus) ne bloque jamais la résolution. Les jets de dégâts saisis par leur total ne sont pas
des dés lus : ils ne sont pas enregistrés ici.

Correction d'une faute de frappe (JU-15) : `POST /api/v1/sessions/{uuid}/rolls/{roll}/correction`, corps
`{operation_id, entered: [faces], lang}` (mêmes règles que `entered` : une face par dé de l'expression, 1..faces, sinon
422). Seul un jet `source: manual` se corrige (422 sinon). Son auteur le corrige tant que le tour n'est pas passé :
refus 403 de code `turn_passed` après un `combat.start`, `combat.next`, `combat.end_turn` ou `combat.end` survenu depuis
le jet (hors combat, aucun tour ne passe avant le prochain combat). Le MJ corrige à tout moment. Un autre joueur : 403 ;
jet du MJ inconnu d'un joueur : 404. Même `operation_id` et mêmes faces : même réponse sans seconde correction ;
autres faces : 409.

La correction remplace le résultat dans le jet (`dice`, `kept`, `total`, `natural`, `crit`), qui prend un nouveau `seq`
(un écran qui se reconnecte reçoit le jet corrigé, un jet déjà vu est remplacé au `roll_id`). Le jet garde sa trace :
`rolled_seq` (rang du jet d'origine) et `corrections[]` (`operation_id`, `event_id`, `by` : `player` ou `gm`, `actor_sub`,
`entered`, `previous_dice`, `previous_total`, `at`). Elle ne rejoue pas les effets que la résolution a déjà appliqués
au plateau : le MJ tranche.

Événement WebSocket `roll.corrected` (nouveau) : `{v, type, event_id (propre à la correction), seq, payload}` où `payload`
est le jet complet corrigé (`roll_id`, `expression`, `dice`, `kept`, `total`, `corrections`, …). Même filtrage que
`roll.result` : un jet secret du MJ n'est envoyé qu'au MJ (ni à la télé, ni aux joueurs, pas même l'indicateur
`gm.rolling`). Le journal reçoit une entrée de type `roll` (même visibilité que le jet) dont `data` porte `corrects`
(le `roll_id`), `by`, `source: manual`, `previous_total`, `total`, `dice` : « Correction du jet par le MJ · … : 19 → 14 ».

MCP HTTP `/mcp` transmet le Bearer au même chemin REST, sans cookie ambigu.
Stdio `rpg-table mcp` recharge RPG_TOKEN_FILE privé600 avant chaque outil,
transmet le JWT au serveur HTTP autoritaire configuré par TABLE_SERVICE_ORIGIN
(HTTPS par défaut, loopback en dev). Stdio ne crée ni DB ni salles concurrentes :
la validation JWT, les tirages, broadcasts et outbox restent dans le serveur.
Résultats d'erreur isError=true avec code commun, sans arguments bruts ; les
arguments inconnus sont refusés avant appel. get_table_state est également
exposé pour vérifier la liaison gm-agents avec session/campagne/univers/édition.
Aucun id ou rôle de liaison donné par un LLM ne fait autorité.

La bascule du consommateur gm-agents est suivie par son ticket15. L'exposition
MCP ne suffit pas à déclarer le roller local remplacé ; table04 ne sera terminé
qu'après preuve et revue de cette intégration.
