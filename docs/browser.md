# Front de jeu et sessions navigateur

Ouvrir `/sessions/<UUID canonique hub>` depuis le lobby. Le joueur ne crée
jamais la table par une lecture : le MJ choisit **Ouvrir la table**, puis
**Relier les agents à la table** s'il souhaite utiliser les consultations ou
le MJ IA. Le rôle, la fiche propre et les participants proviennent du contexte
hub vérifié, avec vérification de l'appartenance actuelle.

Le sélecteur **Langue du récit** transmet `fr` ou `en` aux commandes qui
l’acceptent (resume, jets, actions, narration, consultations et liaison agents).
L’interface reste française ; les mentions légales ne sont pas traduites.

Le front React reprend le modèle d'interaction de l'ancien AIGM
`Play.tsx`, `BattleMap.tsx`, `useGameWebSocket.ts` et utilise le composant local
`rpg-battlemap`. Pions sélectionnés dans les fiches actives, déplacements,
chat, dés, tours, récits officiels et consultations privées utilisent les
commandes existantes. La table confirme chaque état ; le navigateur ne calcule
ni initiative, ni déplacement autorisé, ni résultat de dé. Les conseils ne
s'appliquent jamais automatiquement. Les illustrations publiées passent par le
proxy protégé et affichent les mentions de provenance. La voix exige l'opt-in
hub et une case locale, puis un clic de chargement ; la requête porte
`X-Voice-Consent: true`, crée un Blob local et n'utilise aucun autoplay.

## Enregistrement et configuration SSO

L'administrateur hub enregistre deux clients UI avec
`POST /api/v1/admin/ui-clients` (cookie hub, CSRF et Origin hub) :

| client_id | redirect_uri | audience / scopes |
| --- | --- | --- |
| table | `https://table.jdr.yvenat.eu/auth/callback` | rpg-table / table:read, table:state, table:write |
| table-presence | `https://table.jdr.yvenat.eu/auth/presence/callback` | rpg-hub / hub:state, purpose table_presence |

En développement, remplacer l'origine par l'origine HTTP loopback de la table.
Le client principal doit être enregistré avant celui de présence, sur la même
origine. L'origine canonique est la première `TABLE_ALLOWED_ORIGINS`, ou
`TABLE_UI_ORIGIN` explicitement configurée. Aucun hôte ou redirect de la requête
ne détermine la destination OAuth. Les JWT durent au plus 900 s, sans refresh.

`GET /auth/login?return_to=/sessions/<UUID>` crée directement state et PKCE S256
côté serveur et redirige vers le Hub. Si le compte Hub est connecté, le code du
client enregistré est émis automatiquement ; sinon un seul login Hub est demandé.
`/auth/manual` reste une entrée explicite et stable après logout. L’ancienne entrée
`POST /auth/start` exige toujours nonce et Origin exact.
`/auth/callback` consomme une fois l'état lié au navigateur ; seul
le backend appelle `/oauth/token` avec client_id, redirect_uri, code et
code_verifier. Le JWT n'apparaît ni dans une page, ni dans une URL, ni dans
localStorage/sessionStorage. Le code OAuth transitoire est consommé et le
callback redirige vers un chemin canonique sans query. Les réponses privées
sont `no-store` et les callbacks `no-referrer`.

L’autorisation de présence, déclenchée par **Rejoindre la session** (ou sans clic, voir « Accès rapide »), utilise
`/auth/presence/start` et `/auth/presence/callback`. Authorize et token portent
`session_ref=session/<UUID>`. Le Hub ne présente plus de confirmation redondante ;
un GET authorize ne crée aucune participation. La table vérifie signature, audience hub,
purpose, scope exact, expiration, même sujet que le SSO principal et liaison
session/browser/character. Le jeton reste au serveur et sert exclusivement au
`PUT /api/v1/sessions/<UUID>/presence` hub. Celui-ci revalide compte,
appartenance, client, session navigateur et fiche assignée. Aucun heartbeat
machine ni mutation du roster par SQL.

## Accès rapide

CDC « Accès rapide aux tables », lot 0 (ART-1 à ART-3). Le lien direct d'une partie est son adresse
`/sessions/<UUID>` : le hub l'affiche sur l'accueil (« Reprendre », lien à copier en favori ou sur l'écran d'accueil du
téléphone ; rpg-hub `docs/sessions.md`). Sans session table, la page passe par `/auth/login` puis l'autorisation du
hub : avec une session hub ouverte, le retour est immédiat, sans identifiants ni clic (une seule connexion pour le hub
et toutes les tables) ; sinon le hub demande la connexion et revient à la partie.

Le MJ et le joueur qui a sa fiche dans la campagne rejoignent ensuite leur place sans clic : `browser-context` porte
`seated` (booléen seul, calculé tant que la présence manque), lu dans `GET /api/v1/campaigns/<UUID>/members` du hub et
non dans les participants du contexte, qui ne gardent que les présences des 90 dernières secondes. La page soumet
elle-même le formulaire de présence, une seule fois par onglet. La marque de tentative (`sessionStorage`, aucune donnée
de compte) disparaît dès que la présence est accordée ; si la tentative échoue ou si le hub ne répond pas, le bouton
**Rejoindre la session** reste. Un joueur sans fiche clique, comme avant. Un compte sans rôle dans la partie reçoit 404,
lien direct ou non.

Risque accepté : un lien vers `/sessions/<UUID>` posé sur un autre site (cookies SameSite=Lax envoyés à la navigation)
déclare la présence d'un MJ ou d'un joueur qui a sa fiche, sans geste de sa part. Il faut connaître l'UUID de la partie ;
le hub revérifie compte, appartenance et fiche ; rien n'est lu ni modifié dans la partie. C'est précisément ce que fait
un favori. Preuves : `tests/test_quick_access_browser.py`,
`tests/test_quick_access_real.py` (vraie pile, ignoré sans les dépôts voisins).

## Sélecteur de parties, état conservé, pastilles

CDC « Accès rapide aux tables », lot 4 (ART-7 à ART-9). Dans le coin de la barre (joueur et MJ), **Mes parties** liste
les parties en cours du compte et ouvre l'autre table d'un geste, sans repasser par le hub (objectif < 2 s ; preuve :
`tests/test_game_switcher_browser.py`). La liste vient de `GET /api/v1/me/games` (session navigateur ; sans elle, écran TV compris : 401) : la table
demande au hub `GET /api/v1/games/current?subject=<sujet de la session navigateur>` avec son jeton machine (rpg-hub
`docs/sessions.md`, lot 4 ; campagnes allouées seulement) et ne garde que les parties `running` :
`{session_id, name, gm_type, role, host, url, your_turn}`. `your_turn` est le **seul** élément calculé par la table : vrai
quand le personnage joueur public du compte a le tour de combat dans cette partie (table en pause ou finie : faux).
Lecture d'ART-9 : la pastille signale le tour **de son personnage** ; l'hôte d'une partie au MJ IA la reçoit quand il y
joue un personnage, pas quand il n'y a que le rôle de MJ (aucun « tour » à lui sans personnage).
Aucun pion, nom de personnage, position, ni tour d'un autre compte ne part au navigateur (`tests/test_browser.py`).
Ouvrir une partie repasse par son autorisation, comme le lien direct. La pastille « C'est ton tour dans « … » » mène à
cette partie. Hub injoignable (503) ou une seule partie : pas de sélecteur, la partie continue.

Changer de partie charge l'autre table à la place de celle-ci : la table quittée libère tout (WebSocket, carte Pixi,
sons, images), il n'y a jamais deux tables actives dans l'onglet. Chaque table garde son état dans l'onglet
(**ART-8**) : onglet et vue du joueur, canal et brouillons du fil, action en cours d'écriture, récit et message privé du
MJ en cours, position dans la page. Stockage `sessionStorage` sous `rpg-table-kept:<partie>:<compte>` : rien n'est
envoyé au serveur, rien n'est écrit tant qu'on ne change rien, tout disparaît à la fermeture de l'onglet ; la mémoire
d'un autre compte est effacée au montage (changement d'identité dans l'onglet). Un changement de mode ramène, comme
avant, au premier onglet du mode.

## Cookies, stockage, autorité

Cookies opaques host-only HttpOnly, SameSite=Lax, Path=/ :
`__Host-rpg-session` et `__Host-rpg-login`, Secure en production. En dev :
`rpg-table-dev-session` et `rpg-table-dev-login`, distincts des cookies hub
(les ports ne séparent pas les cookies). Aucun JWT dans les cookies table.

Le stockage privé `browser.sqlite` à côté de la base table contient les JWT
serveur, les hashes des cookies, les pending PKCE et autorisations de présence.
Fichier 0600, propriétaire courant, refus des liens symboliques. Avec une base
non SQLite ou mémoire, stockage temporaire ; `TABLE_BROWSER_DATA_DIR` permet
un répertoire persistant dédié. Conserver ce répertoire dans le volume privé
unique de la table, sans le publier comme fichier statique. Les enregistrements
expirés sont supprimés lors d'une nouvelle connexion. Les demandes OAuth et
verrous heartbeat sont bornés. Une perte du stockage impose une reconnexion.

`GET /auth/me` expose uniquement sujet, expiration, CSRF et origine hub.
`GET /api/v1/sessions/<UUID>/browser-context` expose rôle, fiche, participants,
état de session et disponibilité table/agents/présence. `POST .../heartbeat`
renouvelle la présence de cet utilisateur, avec CSRF et Origin exact.
Les mutations REST par cookie demandent toujours ces deux contrôles. Un bearer
reste réservé au backend, sans Cookie et sans Origin. Le WS navigateur exige
cookie et Origin exact, sous-protocole `rpg-table.v1`, aucune query ni bearer.
Les droits hub sont relus à l'entrée et avant chaque commande/livraison.

Un onglet visible émet un heartbeat HTTP toutes les 30 s et un ping WS toutes
les 25 s ; à partir du deuxième, le ping porte `latency_ms`, l'aller-retour ping→pong précédent
(page santé). Il envoie aussi deux mesures (trame `timing`, accès rapide aux tables, lot 1) : le temps
d'ouverture, du début de la navigation (« Reprendre », lien direct) au premier écran de jeu peint, sauf si l'hôte
n'avait pas encore préparé la table ; et chaque changement de vue, du clic du MJ (ou de l'état reçu) à la nouvelle vue
peinte. Une mesure pendant laquelle l'onglet a été masqué n'est pas envoyée. L'onglet masqué ferme son WS, suspend les renouvellements et attend le
retour visible pour reconnecter. Aucun timer serveur ne simule sa présence.
`POST /auth/logout` vérifie CSRF/Origin, supprime les sessions et grants locaux,
ferme les WS correspondants et empêche le démarrage de tâches en attente avec
cet acteur. Une expiration entraîne la réauthentification, sans refresh caché.
Le logout table ne déconnecte pas le compte hub.

## Construction et preuve

```
npm ci --prefix frontend
npm run --prefix frontend build
.venv/bin/pytest -q tests/test_browser.py tests/test_play_browser_real.py
```

Node est requis à la construction du front seulement. React et ReactDOM sont
verrouillés par `frontend/package-lock.json`, bundlés dans
`rpg_table/static/play/`, inclus dans la roue et dans Docker. Aucun CDN ni
réseau de compilation en production. Mentions MIT livrées avec les assets.

`tests/test_play_browser_real.py` lance les vrais services hub/rules/codex/
characters/media/gm-agents et trois contextes Chromium 390 px : MJ, Alice, Bob.
Login réel par mot de passe via l'API hub, puis les deux formulaires de
connexion automatique et clic de présence dans chaque page ; aucune injection JWT. La seconde fiche est
créée par son propriétaire via l'API et assignée par le hub. La preuve couvre
création explicite MJ, pions propriétaires, déplacement, chat, dés, narration
publique/privée, replay unique, conseils privés, image protégée, voix consentie
sans autoplay, expiration et logout. Seuls les fournisseurs image/LLM/voix
sont scriptés. Les captures sont conservées dans le répertoire temporaire du
test. Les tests locaux couvrent état/PKCE/replay, autre navigateur, signatures
et claims présence, CSRF/Origin, cookies et révocation locale.

Validation du 18 octobre 2026 : 67 tests ciblés PASS (149,61 s), preuve
Playwright humaine PASS (163,25 s), roue avec bundles et licences vérifiée.
La preuve IA de revue finale est suivie séparément par le ticket 13.

## Révocation locale pendant les appels hub

La garde commune de `Hub.authorize` revalide la session navigateur après
l’ultime appel asynchrone. La pagination de `Hub.owners` applique la même garde
avant de restituer le roster. Le contexte conserve cet acteur dans un attribut
Python interne, hors du DTO JSON. Les mutations, lectures protégées, médias,
actions et livraisons WS qui utilisent ces autorisations refusent ainsi une
session supprimée pendant la vérification distante. Les bearers backend sans
marqueur navigateur conservent leur contrôle habituel. Un heartbeat en vol ne
signale pas une présence réussie après un logout local.

Correction P2 de revue indépendante : probe `tests/test_review10.py` conservée
sans modification ; 28 tests probe/browser/rooms PASS (83,65 s), 5 tests de
révocation supplémentaires PASS (21,52 s), 12 tests browser PASS (6,28 s).

## Préparation en arrière-plan et affichage progressif

CDC « Accès rapide aux tables », lot 2 (ART-4 à ART-6).

- **Affichage progressif (ART-5).** Le récit, la pastille de mode et la fiche passent d'abord. Les images lourdes (décor de
  la scène, portrait du PNJ, portraits de l'ordre d'initiative) et la musique de scène ne sont demandées qu'une fois ce
  premier écran peint (`frontend/src/hooks/useSettled.ts`, déclenché par `Gate` : instantané reçu et rendu, puis deux images
  d'animation). Entre-temps le décor de remplacement de la charte tient la place, sans message ; l'image arrive seule.
  Les images sont demandées en basse priorité (`fetchPriority="low"`, `decoding="async"`). Un onglet caché ne retient rien.
- **Rien de plus, rien de caché (ART-17).** Seul le moment des demandes change : ce lot ne demande aucune adresse de plus que
  l'écran n'en affichait déjà, et les écrans lisent l'état de leur rôle (la TV et le téléphone n'appellent jamais l'image
  d'un pion caché, `tests/test_views_browser.py`). Aucun élément secret n'est préchargé.
- **Préparation depuis le hub (ART-4).** Le bundle (`/static/play/app.js`, `app.css`, polices) est public et sans donnée de
  compte : il est servi `Cache-Control: public, max-age=300`, alors que la page de jeu et toute l'API restent en
  `no-store`. Une page du hub peut donc le précharger (`<link rel="prefetch" as="script" href="<table>/static/play/app.js">`
  et `<link rel="prefetch" as="style" href="<table>/static/play/app.css">`) : « Reprendre » ouvre alors une table dont le
  code est déjà chez le joueur. Poser ces liens dans l'accueil du hub est un changement de rpg-hub, hors de ce lot.
- **Objectif de 3 secondes (ART-6).** `tests/test_progressive_browser.py` mesure, dans le navigateur, le temps entre
  la navigation et l'écran de jeu à l'écran (moins de 3 s), l'image de la scène étant retenue par le test.

