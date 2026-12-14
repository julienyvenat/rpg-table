# Images et voix en jeu — tâche 09

Une publication est une commande explicite du MJ courant. Table ne génère aucun
média implicitement, ne révèle pas un asset upstream et ne transmet aucun JWT ni
URL fournisseur au navigateur. `service/table` utilise son émission hub ordinaire
pour l'audience `rpg-media`, scope minimal `media:read`. Les origines restent
configurées par l'opérateur. Le helper `attach_media(app, rooms, actor, query)`
branche les routes et expose `app.state.media_events`.

`POST /api/v1/sessions/{uuid}/media` :

```json
{
  "operation_id": "<uuid stable>",
  "asset_ref": "media:asset/<uuid>",
  "kind": "scene",
  "visibility": "public",
  "job_ref": "media:job/<uuid>"
}
```

`job_ref` est facultatif. Lorsqu'il est fourni, le vrai job doit être terminé et
contenir l'asset. `kind` accepte `scene`, `battlemap`, `token` (asset `portrait`)
et `voice`. Les UUID doivent être canoniques. Chaque asset doit provenir de la
campagne et de l'univers courants ; les images sont PNG/JPEG et les voix WAV/MP3,
au maximum 8 MiB. Une publication publique exige `revealed=true` dans media.
Le MJ révèle d'abord le résultat via la publication media existante, puis donne
cette commande table. Une publication `gm` reste privée.

Table relit les métadonnées après contrôle du job, puis les droits, allocations,
état de session et expiration du MJ avant transaction. Le reçu contient
`operation_id`, `event_id`, `seq`, `asset_ref`. Réessayer la même commande rend
le même reçu après les contrôles actuels. Changer la commande sous la même
opération ou réutiliser une opération chat/état/action renvoie 409.

La transaction écrit un unique `Activity` de type `media.published`, son reçu et
l'outbox du journal hub. Le journal utilise le type hub existant `message`, avec
des données média structurées. Son `event_id` stable assure la déduplication
lors d'une réponse perdue. Les séquences de la room, WebSocket et reprise
habituelles restent communes ; aucune mutation de battlemap/token n'est appliquée
implicitement. Le MJ garde les commandes de carte existantes pour cela.

`GET /api/v1/sessions/{uuid}/media?limit=50&offset=0` renvoie
`{items,total,limit,offset,voice_enabled}`. Chaque item contient `event_id`, `seq`,
`visibility` et `media:{asset_ref,kind,mime,size_bytes,sources}`. Les éléments sont
triés du plus récent au plus ancien. Les lectures distantes sont bornées à la
page demandée (maximum 100). `total` compte les publications historiques de
l'audience ; les assets révoqués sont omis de `items` après contrôle media.
Seules licence, attribution et modifications sont conservées dans `sources` ;
prompts, paramètres de génération, coût et URLs ne sont pas copiés.

`GET /api/v1/sessions/{uuid}/media/{asset_uuid}/file` sert les octets par une route
table protégée, seulement si l'asset a été publié pour cette audience. Le
serveur utilise le chemin UUID fixe de media, refuse redirections et MIME
discordant, borne le fichier à 8 MiB, puis recontrôle révélation et droits
avant réponse. `Cache-Control:no-store` et `X-Content-Type-Options:nosniff` sont
présents. Révoquer l'asset media bloque les téléchargements suivants ; les
événements historiques restent des reçus, sans autorisation de téléchargement.

La voix exige deux consentements : `session.voice_enabled=true` dans le hub
actuel et le choix local du navigateur. Le téléchargement de voix exige
`X-Voice-Consent:true` ; aucun audio n'est chargé ni joué automatiquement. Le
client de la tâche 10 devra demander ce consentement puis utiliser un fetch
authentifié et un Blob local, sans placer le JWT dans une URL. Désactiver la voix
au hub bloque aussi une publication ou un téléchargement déjà préparé. Le
serveur ne peut pas retirer un fichier déjà téléchargé du navigateur.

| Situation | Réponse |
| --- | --- |
| Publication par joueur ou identité machine | 403 |
| Asset privé/inconnu pour l'audience du fichier | 404 |
| Campagne, univers, type, MIME, révélation ou job invalides | 422 |
| Voix désactivée dans la session | 409 `voice_disabled` |
| Consentement local voix absent | 403 `voice_consent_required` |
| Opération déjà utilisée pour une autre commande | 409 |
| Identité expirée / exclusion actuelle | 401 / 404 |
| Source indisponible, fichier excessif ou réponse invalide | 503 |

## Image de scène en attente (messages guidés, lot 2)

`POST /media` accepte aussi `{operation_id, job_ref, kind: "scene", visibility}` sans `asset_ref` : une image dont le job
rpg-media n'est pas fini, ou a échoué. Le reçu porte `pending_id` ; l'événement `media.pending`
`{pending_id, kind}` (même visibilité) fait afficher le visuel de remplacement. En arrière-plan (`media_recovery.py`,
table `PendingImage`, suivi repris au démarrage), la table relit le job avec l'attente bornée de rpg-media
(`wait_seconds=25`, la notification « image prête »). S'il a échoué, elle demande `POST /api/v1/jobs/{id}/regenerate`
avec la campagne de la partie (rpg-media refuse un job d'une autre campagne ; deux fois au plus) ; prêt, l'asset est révélé au nom du MJ si la diffusion est publique
(`PATCH /api/v1/assets/{id}/visibility`, jeton de service `media:generate`), contrôlé comme une publication, puis
publié (`media.published` avec `pending_id`, journal du hub). Le MJ qui l'a demandé doit l'être encore. Abandon
(regénérations épuisées, 15 minutes, job introuvable, MJ retiré) ou choix de l'hôte : `media.dropped`
`{pending_id, reason: failed|host}`. Les codes d'erreur des jobs restent dans les journaux de la table.

| Route | Qui | Effet |
| --- | --- | --- |
| `POST /media/pending/{uuid}/retry` `{operation_id}` | hôte | relit le job tout de suite, regénérations remises à zéro |
| `POST /media/pending/{uuid}/drop` `{operation_id}` | hôte | « Continuer sans l'image » : `media.dropped` (`host`) |

`GET /media` ajoute `pending` : les images encore attendues de l'audience (`pending_id`, `kind`, `visibility`,
`status`, `event_id`, `seq`). Joueur, TV et MJ IA (jeton de service) n'ont pas les deux routes de l'hôte (403).

Le vrai directeur gm-agents émet `media.requested` (job_id, kind, status) et
`media.failed` (kind/code). Le client SSE et sa relecture acceptent ces deux
événements, toujours privés MJ, sans interrompre le tour et sans publier
automatiquement l'asset. Aucun endpoint machine supplémentaire gm-agents n'est
ouvert ; le suivi d'un job connu se fait chez media.

```sh
.venv/bin/pytest -q tests/test_media_events.py tests/test_agent_client.py
.venv/bin/pytest -q tests/test_media_events_real.py
```

La preuve réelle utilise les vrais hub, media, rules, codex et characters,
JWT et émissions HTTP ordinaires. Seuls les fournisseurs image et audio sont
déterministes (`fake-image`, `fake-speech`), sans service métier simulé. Le
fournisseur audio produit une tonalité WAV, sans prétendre simuler une voix
parlée. Les jobs, révélations, fichiers, publication WebSocket, journal,
opt-in/opt-out hub, redémarrage, révocation et exclusion passent par les vrais
contrats. La clôture de 09 reste conditionnée au PASS de 08.
