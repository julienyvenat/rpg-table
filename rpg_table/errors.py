from uuid import UUID, uuid4

MESSAGES = {400: 'Invalid request', 401: 'Authentication required', 403: 'Forbidden',
    404: 'Not found', 413: 'File too large', 409: 'State changed', 422: 'Invalid parameters',
    429: 'Rate limit exceeded', 500: 'Internal error', 503: 'Service unavailable'}
CODES = {400: 'bad_request', 401: 'unauthorized', 403: 'forbidden', 404: 'not_found', 413: 'payload_too_large',
    409: 'conflict', 422: 'validation_error', 429: 'rate_limited',
    500: 'internal_error', 503: 'service_unavailable'}


class TableError(Exception):
    def __init__(self, status: int, *, code=None, details=None):
        self.status = status
        self.code = code or CODES.get(status, 'internal_error')
        self.details = details or []


class SessionClosed(TableError):
    """La séance est close au hub (409 « conflict » inchangé) : une WebSocket ouverte est fermée en 4410, partie terminée."""

    def __init__(self):
        super().__init__(409)


def request_id(value=None):
    """A valid incoming UUID, else the current action's id (SA-7: one id along the whole path), else a new one."""
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError):
        from rpg_table.logging_utils import current_request_id
        return current_request_id() or str(uuid4())


def envelope(error: TableError, rid: str):
    return {'error': {'code': error.code, 'message': MESSAGES.get(error.status, 'Request failed'), 'details': error.details}, 'request_id': rid}
