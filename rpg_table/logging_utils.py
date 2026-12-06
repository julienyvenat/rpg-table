"""Only fixed, structured events go to this logger; protocol stdout stays clean.

Every line carries the context of the current action (`request_id`, `session_id`, `user_id`) and goes through a
secret-pattern filter; outgoing httpx calls carry the action's `X-Request-ID` (rpg-platform
`docs/conventions-inter-services.md`, « Contexte d'une action et propagation »). The last filtered lines also stay
in memory for the health collector (`GET /healthz/journaux`, « Point de santé enrichi et collecte »).
"""
from collections import deque
from contextvars import ContextVar
from datetime import datetime, timezone
import json
import logging
import logging.config
from itertools import islice
import re
import sys
import threading
from uuid import uuid4

LOGGER_NAME = 'rpg-table.requests'
# One mutable dict per action (HTTP request, WebSocket command, queued AI turn): values bound in a child task stay visible.
CONTEXT = ContextVar('table_log_context', default=None)
CONTEXT_FIELDS = ('request_id', 'session_id', 'user_id')
# Set `extensions={NO_REQUEST_ID: True}` on a call to a third-party provider: the id stays internal.
NO_REQUEST_ID = 'rpg_no_request_id'

_SECRET = re.compile(
    r"(?P<pair>(?i:password|passwd|secret|token|api[_-]?key)\\?\"?\s*[=:]\s*\\?\"?)[^\s\"\\&,;}]+"
    r"|(?i:bearer)\s+[\w.~+/=-]+"
    r"|eyJ[\w-]{4,}\.[\w-]{4,}\.[\w-]*"
    r"|sk-(?:ant-|or-)?[\w-]{8,}"
    r"|AIza[\w-]{20,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)"
    r"|(?P<scheme>://)[^/\s:@\"]+:[^/\s@\"]+@"
    r"|(?P<sig>[?&](?i:sig|signature|x-amz-signature)=)[^&\s\"]+", re.S)
# Words without which no pattern can match: most lines skip the regular expression.
_TRIGGERS = ('passw', 'secret', 'token', 'api_key', 'api-key', 'apikey', 'bearer', 'eyj', 'sk-', 'aiza', 'private key', '://', 'sig=', 'signature=')


def timestamp(moment):
    return moment.isoformat(timespec='milliseconds').replace('+00:00', 'Z')


# Démarrage du processus (dernier redémarrage), rendu par /healthz.
STARTED_AT = timestamp(datetime.now(timezone.utc))


class Journal:
    """Anneau des 5 000 dernières lignes telles qu'écrites (déjà filtrées), numérotées pour le collecteur."""
    def __init__(self, size=5000):
        self.instance, self.lines, self.seq, self.lock = str(uuid4()), deque(maxlen=size), 0, threading.Lock()

    def append(self, text):
        with self.lock:
            self.seq += 1
            self.lines.append((self.seq, text))

    def read(self, after, limit):
        with self.lock:
            first = self.lines[0][0] if self.lines else self.seq + 1
            rows = list(islice(self.lines, max(0, after + 1 - first), max(0, after + 1 - first) + limit))
        # Corps JSON assemblé par raccord de chaînes : aucune ligne n'est décodée ni réencodée (surcoût < 1 %).
        lines = ','.join('{"seq":%d,%s' % (seq, text[1:]) for seq, text in rows)
        return '{"instance":%s,"next":%d,"lost":%d,"lines":[%s]}' % (
            json.dumps(self.instance), rows[-1][0] if rows else after, max(0, first - 1 - after), lines)


JOURNAL = Journal()


def redact(text):
    """Safety net: replace known secret shapes (keys, tokens, passwords, signed URLs) by `[redacted]`."""
    lowered = text.lower()
    if not any(word in lowered for word in _TRIGGERS):
        return text
    def mask(match):
        prefix = match.group('pair') or match.group('scheme') or match.group('sig') or ''
        return prefix + '[redacted]' + ('@' if match.group('scheme') else '')
    return _SECRET.sub(mask, text)


def begin(request_id, **fields):
    """Open the context of one action; returns the token for `CONTEXT.reset`."""
    token = CONTEXT.set({'request_id': request_id})
    bind(**fields)
    return token


def bind(**fields):
    context = CONTEXT.get()
    if context is not None:
        context.update({key: str(value) for key, value in fields.items() if key in CONTEXT_FIELDS and value})


def current_request_id():
    return (CONTEXT.get() or {}).get('request_id')


def line(event, message, level='INFO', **fields):
    """One JSON line: fixed message, action context, then the caller's allowlisted fields."""
    out = {'timestamp': timestamp(datetime.now(timezone.utc)),
           'level': level, 'service': 'rpg-table', 'event': event, 'message': message, **(CONTEXT.get() or {}), **fields}
    text = redact(json.dumps(out, ensure_ascii=False))
    # Les sondes /healthz (Docker, collecteur) n'encombrent pas l'anneau.
    if not (event == 'http.completed' and str(fields.get('route', '')).startswith('/healthz')):
        JOURNAL.append(text)
    return text


def log_event(event, message, level='INFO', **fields):
    """Never raises: a failing journal must not stop the request or the WebSocket it describes."""
    try:
        logging.getLogger(LOGGER_NAME).log(getattr(logging, level), line(event, message, level, **fields))
    except Exception:
        pass


class LibraryFormatter(logging.Formatter):
    """uvicorn, httpx, mcp, asyncio…: never their raw message or traceback, only the context."""
    def format(self, record):
        return line('library_event', 'Library event', record.levelname)


LOG_CONFIG = {
    'version': 1, 'disable_existing_loggers': False,
    'formatters': {'json': {'()': LibraryFormatter}},
    'handlers': {'stderr': {'class': 'logging.StreamHandler', 'stream': 'ext://sys.stderr', 'formatter': 'json'}},
    'root': {'level': 'WARNING', 'handlers': ['stderr']},
    'loggers': {name: {'handlers': [], 'propagate': True, 'level': 'INFO'} for name in ('uvicorn', 'uvicorn.error')},
}


def propagate_request_id():
    """Every httpx/httpx2 call made during an action carries its `X-Request-ID`, unless the caller set one."""
    import importlib
    classes = []
    for name in ('httpx', 'httpx2'):
        try:
            module = importlib.import_module(name)
        except ImportError:
            continue
        classes += [module.Client, module.AsyncClient]
    for cls in classes:
        send = cls.send
        if getattr(send, '_rpg_table_request_id', False):
            continue

        def wrapper(self, request, *args, _send=send, **kwargs):
            ident = current_request_id()
            if ident and 'x-request-id' not in request.headers and not request.extensions.get(NO_REQUEST_ID):
                request.headers['X-Request-ID'] = ident
            return _send(self, request, *args, **kwargs)
        wrapper._rpg_table_request_id = True
        cls.send = wrapper


def configure_logging():
    logging.config.dictConfig(LOG_CONFIG)
    logger = logging.getLogger(LOGGER_NAME)
    logger.handlers.clear()
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter('%(message)s'))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    propagate_request_id()
