# Salles, identité et chat — livraison 02

Le backend accepte des connexions WebSocket Bearer et le sous-protocole
`rpg-table.v1`. La session doit être running dans le hub ; le joueur doit
être un participant présent avec personnage assigné. Le MJ courant peut
rejoindre sans fiche. JWT en URL, cookie et Origin navigateur sont refusés
à cette phase ; le client navigateur SSO est réservé à la tâche10.

Configuration : voir `.env.example`. En production, issuer et JWKS du hub
HTTPS sont les valeurs par défaut. Le client machine `table` doit être
provisionné dans le hub avec audience `rpg-hub`, scopes `hub:read`,
`hub:membership`, `hub:append` et les campagnes allouées gm. Son secret est
stocké dans `TABLE_HUB_SECRET_FILE`, fichier régulier privé600 appartenant à
l'utilisateur du processus, sans lien symbolique, dans un dossier non modifiable par le groupe ou les autres
(lecture stricte de rpg-kit : tout écart est un 503 générique, le secret n'est jamais envoyé). Table obtient des JWT courts
par l'API du hub ; aucun secret ne passe dans les arguments de lancement.

En local uniquement, `TABLE_DEVELOPMENT=true` autorise les origines HTTP
loopback. Utiliser issuer et URL JWKS réellement configurés dans le hub local.
L'issuer dev du script plateforme exige aussi son réglage explicite ; il ne
prouve pas la bascule production. Le serveur utilise un seul worker.

Après installation `pip install -e '.[dev,integration]'`, lancer
`rpg-table serve`. Le MJ crée la table par
`POST /api/v1/sessions/{uuid}/table` avec son Bearer table:write.
Une connexion WS `/api/v1/sessions/{uuid}/ws` avec Authorization Bearer
(et sans Origin navigateur) commence par `resume`, puis reçoit session.ready,
state.snapshot, chat.message de reprise et presence.updated.
`chat.send`, `ping` et `resume` sont les commandes de cette livraison ; les
commandes de carte/dés/combat/agents seront ajoutées par les tâches suivantes.
Le snapshot courant porte version/last_seq/phase ; l'état de jeu complet
appartient à la tâche03. Voir [contrat](websocket-v1.md).

REST disponible : POST table et chat, GET state/events/presence. Lecture
scope table:read, chat/connexion table:state, création table:write + rôle MJ.
Les lectures privées contrôlent aussi le hub actuel (plus strict que le délai
maximal permis par les claims). Les écritures et livraisons WS vérifient le
hub ; exclusion, révocation du client machine et hub indisponible ferment
l'accès. L'expiration ferme aussi une socket qui ne transmet plus de message.

Le chat et son outbox sont enregistrés ensemble avant diffusion. Une reprise
du même operation_id/sujet/session ne produit qu'un message ; autre contenu
répond409. Les pages d'événements sont ordonnées par séquence/id, limit1..200,
offset>=0. La présence compte les sujets actuellement autorisés une seule fois
même avec plusieurs onglets. Aucun rôle ou auteur fourni par le client ne fait
autorité. Message limité2000caractères, trame64Kio,10commandes/s burst20 par
sujet ; sortie100événements par connexion et délai5s, puis fermeture1013.

Le worker outbox envoie au vrai journal hub avec event_id UUID stable et
provenance humaine validée. Une panne entraîne retry exponentiel plafonné300s ;
un conflit de contenu journal409 marque failed et exige diagnostic opérateur.
Les lignes pending sont reprises au démarrage. L'ack chat expose pending/sent/
failed ; il n'affirme pas une journalisation distante avant accusé hub.
Aucune URL utilisateur, trace amont, token, chat ou cookie dans les logs.
La corrélation expose X-Request-ID et l'enveloppe commune sans entrée brute.

## Preuves et limites d'intégration

`pytest -q` exécute les tests locaux. Les tests de salles importent le vrai
dépôt frère rpg-hub et utilisent son application ASGI, ses migrations, clés
production RSA, émetteur, JWKS, appartenance et journal, avec transport HTTP
ASGI. Les données/clefs sont créées exclusivement en répertoire temporaire.
Le seed des comptes/campagnes/participants contourne seulement la création des
contenus characters/codex, hors périmètre02 ; aucun validateur hub n'est doublé.
Sans dépôt frère ou extra integration, ces tests sont explicitement skipped.
Ils ne prouvent pas TLS/proxy ni navigation navigateur.

La présence hub expire90s. Le test prouve qu'un joueur expiré ne rejoint plus
la salle et que l'API hub refuse le heartbeat machine. Le parcours navigateur utilise
maintenant le second consentement hub `table-presence` : son jeton humain reste
au serveur et l'onglet visible renouvelle sa présence toutes les 30 s. Le JWT
SSO audience table ne remplace pas ce jeton. Voir [browser.md](browser.md) et
la preuve Playwright à deux joueurs du ticket10. Aucun renouvellement machine
ni tolérance de présence périmée.

Le stockage chat est le schéma initial SQLModel/SQLite. L'état complet et les
migrations d'évolution, puis la preuve PostgreSQL, restent aux étapes suivantes.
Pas de prétention de conformité production multi-instance.

## État persistant — livraison 03

`PUT /api/v1/sessions/{uuid}/state` ou WS `state.replace` (MJ, table:write)
remplace atomiquement la carte/grille, les jetons et la phase avec
`operation_id`, `expected_version` et `state`. L'API valide limites de grille,
empreintes, identifiants/refs canoniques et unicité des jetons ; aucune écriture
partielle en cas d'erreur. État sérialisé limité60000octets UTF-8 (propriétaires
inclus) pour garder snapshot et événement sous la limite WS64Kio. Le propriétaire d'un PJ est dérivé du roster hub
paginé, jamais fourni dans la commande. Une fiche absente du roster est refusée.
Les fonctionnalités de déplacement/combat seront ajoutées aux tâches05/06.

Une version périmée répond409 ; une répétition exacte du même operation_id
renvoie le reçu existant, sans nouvel événement. Réutiliser cet identifiant
avec un autre état ou un message chat répond409. Chaque événement state.updated
porte l'état correspondant à sa version. Snapshot, événements paginés et WS
live/replay sont projetés par rôle, sans jeton gm dans les vues joueur.
Les textes de nom bilingues sont explicitement conservés avec clés en/fr.

Le schéma est désormais versionné dans table_schema_version : migration1
adopte les trois tables initiales02 sans supprimer de message/outbox ; migration2
ajoute persistentstate et stateevent ; migration3 conserve l'identité des
jetons pour interdire la réattribution d'un id supprimé à une autre source/salle. L'ordre de migration et le marqueur de
version sont atomiques ; base d'une version future ou ancien schéma inconnu
refusés. Lancer une version plus ancienne après migration n'est pas supporté.
Les migrations sont exécutées au démarrage, sous verrou SQL ; faire une copie
de sauvegarde avant mise à niveau. SQLite et reconnexion/redémarrage sont
prouvés par tests, PostgreSQL reste à valider avant conformité production.
