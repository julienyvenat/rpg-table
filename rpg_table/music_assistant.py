"""Music Assistant, source musicale optionnelle de l'hôte (CDC « Pupitre d'ambiance », lot 4, PA-12, PA-13).

Option de déploiement, jamais une obligation : sans `TABLE_MUSIC_ASSISTANT_URL` et son jeton, la table ne propose que la
bibliothèque libre. Music Assistant joue la musique de l'ambiance sur une enceinte de la pièce de l'hôte, par son API
HTTP (`POST /api`, `{command, args}`, jeton Bearer). Les joueurs à distance gardent le lecteur de la plateforme.
Le jeton n'apparaît jamais dans un journal ni une réponse.
"""
import httpx
from rpg_kit.secrets import PrivateFileError, read_private_file

from rpg_table.errors import TableError

TIMEOUT = 3


class MusicAssistant:
    def __init__(self, url, token_file, *, transport=None):
        # Jeton relu à chaque appel (fichier mode 600, comme le secret du hub) : un fichier absent ou mal protégé rend
        # seulement l'option indisponible, la table démarre quand même.
        self.url, self.token_file, self.transport = url.rstrip('/'), token_file, transport
        self.sent = {}  # session -> dernière commande réussie ('play', lecteur, adresse, volume) ou ('stop', lecteur)

    async def call(self, command, args):
        """Une commande ; serveur injoignable, refus ou réponse d'erreur : 503 (la table se replie sur la bibliothèque)."""
        try:
            token = read_private_file(self.token_file, 4096).decode().strip()
        except (PrivateFileError, UnicodeError, OSError, TypeError):
            raise TableError(503) from None
        if not token:
            raise TableError(503)
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT, trust_env=False, follow_redirects=False,
                                         transport=self.transport) as client:
                response = await client.post(self.url + '/api', json={'command': command, 'args': args},
                                             headers={'Authorization': 'Bearer ' + token})
                body = response.json() if response.content else None
        except (httpx.HTTPError, OSError, ValueError):
            raise TableError(503) from None
        if response.status_code != 200 or (isinstance(body, dict) and ('error_code' in body or 'error' in body)):
            raise TableError(503)
        return body

    async def players(self):
        body = await self.call('players/all', {})
        if not isinstance(body, list):
            raise TableError(503)
        return [{'id': p['player_id'], 'name': str(p.get('name') or p['player_id'])[:100], 'available': bool(p.get('available'))}
                for p in body if isinstance(p, dict) and isinstance(p.get('player_id'), str)]

    async def apply(self, session, wanted):
        """Joue `('play', lecteur, adresse, volume)` ou `('stop', lecteur)` ; rien si c'est déjà la dernière commande
        réussie. Une commande en échec sera renvoyée au prochain changement."""
        if self.sent.get(session) == wanted:
            return
        if wanted[0] == 'stop':
            await self.call('players/cmd/stop', {'player_id': wanted[1]})
        else:
            _, player, url, volume = wanted
            await self.call('players/cmd/volume_set', {'player_id': player, 'volume_level': volume})
            previous = self.sent.get(session)
            if not (previous and previous[:3] == wanted[:3]):
                await self.call('player_queues/play_media', {'queue_id': player, 'media': [url], 'option': 'replace'})
                # Les écrans bouclent la musique (mixer.ts) ; l'enceinte aussi, sinon elle se tait au bout de la piste.
                await self.call('player_queues/repeat', {'queue_id': player, 'repeat_mode': 'one'})
        self.sent[session] = wanted
