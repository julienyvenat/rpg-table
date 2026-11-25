from dataclasses import dataclass
import os
from pathlib import Path
from urllib.parse import urlsplit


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
            allowed_origins=tuple(o.strip() for o in os.environ.get('TABLE_ALLOWED_ORIGINS', cls.allowed_origins[0]).split(',') if o.strip()))
