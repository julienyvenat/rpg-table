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
