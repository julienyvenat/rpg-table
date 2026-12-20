from dataclasses import dataclass, field
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from rpg_table.voice_chat import DEFAULT_TTL_S as TURN_TTL_S


DEFAULT_AGENT_TURN_TIMEOUT_S = 120
MAX_AGENT_TURN_TIMEOUT_S = 240


def trusted_url(value: str, development: bool, *, origin=False):
    url = urlsplit(value)
    if (not url.hostname or url.username or url.password or url.query or url.fragment
            or url.scheme != 'https' and not (development and url.scheme == 'http'
                and url.hostname in ('localhost', '127.0.0.1', '::1'))
            or origin and url.path not in ('', '/')):
        raise ValueError('Invalid trusted endpoint')


@dataclass(frozen=True)
class Settings:
    database_url: str = 'sqlite:///./var/table.sqlite'
    development: bool = False
    issuer: str = 'https://hub.jdr.yvenat.eu'
    jwks_url: str = 'https://hub.jdr.yvenat.eu/.well-known/jwks.json'
    hub_origin: str = 'https://hub.jdr.yvenat.eu'
    gm_agents_origin: str = 'https://gm-agents.jdr.yvenat.eu'
    media_origin: str = 'https://media.jdr.yvenat.eu'
    characters_origin: str = 'https://characters.jdr.yvenat.eu'
    codex_origin: str = 'https://codex.jdr.yvenat.eu'
    rules_origin: str = 'https://rules.jdr.yvenat.eu'
    hub_secret_file: Path | None = None
    allowed_origins: tuple[str, ...] = ('https://table.jdr.yvenat.eu',)
    agent_turn_timeout_s: int = DEFAULT_AGENT_TURN_TIMEOUT_S
    # Pupitre d'ambiance, lot 4 (PA-12) : Music Assistant de l'hôte, option ; jeton lu dans un fichier (secret).
    music_assistant_url: str | None = None
    music_assistant_token_file: Path | None = None
    # Chat vocal, lot 0 (CV-11) : relais TURN de la plateforme (coturn) et son secret partagé (.env, jamais affiché).
    turn_urls: tuple[str, ...] = ()
    turn_secret: str | None = field(default=None, repr=False)
    turn_ttl_s: int = TURN_TTL_S

    def __post_init__(self):
        if type(self.agent_turn_timeout_s) is not int or not 30 <= self.agent_turn_timeout_s <= MAX_AGENT_TURN_TIMEOUT_S:
            raise ValueError('Agent turn timeout must be an integer between 30 and 240 seconds')
        for origin in (self.hub_origin, self.gm_agents_origin, self.media_origin, self.characters_origin, self.codex_origin, self.rules_origin):
            trusted_url(origin, self.development, origin=True)
        trusted_url(self.jwks_url, self.development)
        if self.issuer == 'urn:rpg:dev:local':
            if not self.development:
                raise ValueError('Development issuer is forbidden')
        else:
            trusted_url(self.issuer, self.development, origin=True)
        for origin in self.allowed_origins:
            trusted_url(origin, self.development, origin=True)
        if bool(self.music_assistant_url) != bool(self.music_assistant_token_file):
            raise ValueError('Music Assistant needs both its URL and its token file')
        if self.music_assistant_url and not re.fullmatch(r'https?://[A-Za-z0-9.-]+(:\d{1,5})?/?', self.music_assistant_url):
            # Serveur de la pièce de l'hôte, souvent en http sur son réseau local : adresse simple, sans chemin ni identifiants.
            raise ValueError('Music Assistant URL must be http(s)://host[:port]')
        if self.turn_urls and len(self.turn_secret or '') < 32:
            raise ValueError('The TURN relay needs its shared secret (32 characters at least)')
        for url in self.turn_urls:
            # `turn:` seulement : le relais de la plateforme tourne sans TLS (le son est déjà chiffré DTLS-SRTP).
            if not re.fullmatch(r'turn:[A-Za-z0-9.-]+(:\d{1,5})?(\?transport=(udp|tcp))?', url):
                raise ValueError('TURN URL must be turn:host[:port][?transport=udp|tcp]')
        if type(self.turn_ttl_s) is not int or not 600 <= self.turn_ttl_s <= 86400:
            raise ValueError('TURN credential lifetime must be an integer between 600 and 86400 seconds')

    @classmethod
    def from_env(cls):
        mode = os.environ.get('TABLE_DEVELOPMENT', 'false')
        if mode not in ('true', 'false'):
            raise ValueError('Invalid development setting')
        if os.environ.get('WEB_CONCURRENCY', '1') != '1':
            raise ValueError('Table requires one worker')
        return cls(agent_turn_timeout_s=int(os.environ.get('TABLE_AGENT_TURN_TIMEOUT_S', DEFAULT_AGENT_TURN_TIMEOUT_S)),
            database_url=os.environ.get('TABLE_DATABASE_URL', cls.database_url),
            development=mode == 'true', issuer=os.environ.get('TABLE_ISSUER', cls.issuer),
            jwks_url=os.environ.get('TABLE_JWKS_URL', cls.jwks_url),
            hub_origin=os.environ.get('TABLE_HUB_ORIGIN', cls.hub_origin),
            gm_agents_origin=os.environ.get('TABLE_GM_AGENTS_ORIGIN', cls.gm_agents_origin),
            media_origin=os.environ.get('TABLE_MEDIA_ORIGIN', cls.media_origin),
            characters_origin=os.environ.get('TABLE_CHARACTERS_ORIGIN', cls.characters_origin),
            codex_origin=os.environ.get('TABLE_CODEX_ORIGIN', cls.codex_origin),
            rules_origin=os.environ.get('TABLE_RULES_ORIGIN', cls.rules_origin),
            hub_secret_file=Path(os.environ['TABLE_HUB_SECRET_FILE']) if os.environ.get('TABLE_HUB_SECRET_FILE') else None,
            music_assistant_url=os.environ.get('TABLE_MUSIC_ASSISTANT_URL') or None,
            music_assistant_token_file=Path(os.environ['TABLE_MUSIC_ASSISTANT_TOKEN_FILE'])
            if os.environ.get('TABLE_MUSIC_ASSISTANT_TOKEN_FILE') else None,
            turn_urls=tuple(u.strip() for u in os.environ.get('TABLE_TURN_URLS', '').split(',') if u.strip()),
            turn_secret=os.environ.get('TABLE_TURN_SECRET') or None,
            turn_ttl_s=int(os.environ.get('TABLE_TURN_TTL_S', TURN_TTL_S)),
            allowed_origins=tuple(o.strip() for o in os.environ.get('TABLE_ALLOWED_ORIGINS', cls.allowed_origins[0]).split(',') if o.strip()))
