# Revue indépendante09 — médias en jeu

Commit examiné : `630461d`. **PASS fonctionnel et sécurité** après PASS08. Tests exécutés dans un checkout exact séparé des travaux10 ; aucun code métier modifié.

Publication explicite du MJ humain courant, asset/job réels et même campagne/univers, type/MIME/8MiB, révélation publique et voix activée au hub vérifiés après les lectures distantes. L’événement, son reçu et l’outbox message hub sont atomiques et dédupliqués. Origine média fixe, JWT backend dédié media:read, aucun URL fournisseur/prompt/coût/paramètre génératif transmis au navigateur ; attributions légales conservées.

Les pages et replays filtrent les publications privées ; total documenté comme nombre historique de publications de cette audience, fichiers révoqués retirés des items. Le proxy refuse redirections/MIME incohérent/fichier excessif, recontrôle révélation et autorisation après collecte, retourne no-store/nosniff. Une voix exige activation courante du hub et consentement local explicite ; le choix local devra être demandé par le frontend10, sans autoplay. Les événements media.requested/failed du GM restent privés, sans publication automatique.

Validation indépendante sur630461d :

- `tests/test_media_events.py tests/test_agent_client.py tests/test_skeleton.py` : **40PASS en35,60s**.
- Probes séparées `tests/test_review09.py` : **2PASS en10,04s** ; dépublication et opt-out voix pendant le transfert empêchent le retour des octets.
- `tests/test_media_events_real.py` : **1PASS sans skip en50,01s** ; vrais services/JWT/émissionsHTTP, jobs/révélation API, images/battlemap/token/voix, WS, hub opt-in/out, consentement, journal relivré deux fois avec event_id unique, restart/révocation/exclusion/panne. Fournisseurs image/audio déterministes seulement ; le WAV est une tonalité, pas une preuve de qualité d’une voix parlée réelle.

Aucun déploiement ni frontend10 validé par ce PASS. Le navigateur doit lire le fichier protégé après consentement et garder le JWT hors URL. Le checkout temporaire et ses liens ont été supprimés après arrêt de la pile ; rebuild de l’image finale requis en13.
