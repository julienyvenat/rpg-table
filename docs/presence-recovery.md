# Présence et reprise des actions

Une interruption du Hub (503/429 ou transport) ne supprime pas une autorisation
locale de présence encore valide. Le heartbeat renvoie toujours l’erreur ; il ne
modifie ni expiration ni dernier succès. Les gardes Hub restent obligatoires sur
chaque commande et livraison. Les refus définitifs révoquent la présence, sans
supprimer une autorisation qui aurait été remplacée pendant l’attente.

L’acteur est revalidé après acquisition du verrou heartbeat et après réponse du
Hub ; un ACK reçu après expiration, remplacement ou déconnexion ne renouvelle pas
le droit. Le cookie principal reste distinct de l’autorisation de présence.

Le navigateur conserve son contexte lors des erreurs temporaires. Un WebSocket
inactif est fermé1013, puis reconnecté ;1008 déclenche une vérification de contexte
avant de décider entre reconnexion et nouvelle autorisation. Les contrôles serveur
restent la source de vérité. Une révocation réelle ne restitue aucune donnée.

Les actions de l’utilisateur en cours sont retrouvées après rechargement. Le
polling ne perd pas leur identifiant lors d’un503. Le bouton Agir reste désactivé
tant que l’action n’est pas terminée ; une action incertaine propose **Vérifier le
tour en cours**, qui consulte le reçu existant sans démarrer de nouveau tour.
Un envoi dont la réponse est perdue conserve son UUID et son contenu lors de la
reprise. Le brouillon de transport est retiré lorsque son reçu est retrouvé.

Validation du lot :56tests backend ciblés dont vraie intégration inter-services,
12sondes de sécurité indépendantes et9tests navigateur (bundle construit réel,
HTTP/WS simulés). Aucun changement de scope, délai d’autorisation, modèle ou schéma.
