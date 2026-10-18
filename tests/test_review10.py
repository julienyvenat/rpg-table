"""Independent local-session revocation race against actual hub/room authority."""
from uuid import uuid4

from rpg_table.browser import digest
from tests.test_rooms import live, path


def test_local_logout_during_hub_authorization_prevents_chat_commit(live):
    app = live.app
    browser = app.state.browser
    cookie = 'review-browser-session'
    token = live.tokens['gm']
    import jwt
    claims = jwt.decode(token, options={'verify_signature': False})
    with browser.db() as db:
        db.execute('INSERT INTO browser_session VALUES (?,?,?,?)',
            (digest(cookie), token, claims['sub'], claims['exp']))
    live.client.cookies.set(browser.cookie, cookie)
    original = app.state.hub.request

    async def request_then_logout(method, route, *args, **kwargs):
        value = await original(method, route, *args, **kwargs)
        if route == '/api/v1/identity/check':
            browser.logout(cookie)
        return value

    app.state.hub.request = request_then_logout
    response = live.client.post(path(live, 'chat'),
        headers={'Origin': browser.origin, 'X-CSRF-Token': browser.csrf(cookie)},
        json={'operation_id': str(uuid4()), 'text': 'Must not commit after logout'})
    assert response.status_code == 401
    assert app.state.store.messages(live.session_id)[1] == 0


def test_valid_cookie_can_read_and_write_then_logout_refuses_it(live):
    import jwt
    browser = live.app.state.browser
    cookie = 'review-valid-browser-session'
    token = live.tokens['gm']
    claims = jwt.decode(token, options={'verify_signature': False})
    with browser.db() as db:
        db.execute('INSERT INTO browser_session VALUES (?,?,?,?)',
            (digest(cookie), token, claims['sub'], claims['exp']))
    live.client.cookies.set(browser.cookie, cookie)
    assert live.client.get(path(live, 'state')).status_code == 200
    response = live.client.post(path(live, 'chat'),
        headers={'Origin': browser.origin, 'X-CSRF-Token': browser.csrf(cookie)},
        json={'operation_id': str(uuid4()), 'text': 'Valid browser command'})
    assert response.status_code == 200
    browser.logout(cookie)
    assert live.client.get(path(live, 'state')).status_code == 401
