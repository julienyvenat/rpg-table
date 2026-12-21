"""Messages d'erreur guidés, lot 4 : « Signaler un problème » depuis la table (ME-8 à ME-10), face au vrai hub.

La table authentifie le joueur, puis transmet au hub avec son jeton de service ; le signalement apparaît dans la page
admin (relié aux journaux du moment) et nulle part ailleurs."""
import base64
from uuid import uuid4

from tests.test_rooms import auth, live, path  # noqa: F401 (fixture)


def report(live, who, status=202, **body):
    response = live.client.post(path(live, 'reports'), headers=auth(live, who),
                                json={'screen': 'player', 'operation_id': str(uuid4())} | body)
    assert response.status_code == status, response.text
    return response.json()


def admin_reports(live, who):
    """Page admin du hub, lue avec la session navigateur de `who` (outsider est l'admin de la plateforme)."""
    from fastapi.testclient import TestClient
    hub = TestClient(live.hub, base_url='https://hub.jdr.yvenat.eu')
    hub.cookies.set(live.hub.state.settings.cookie_name, live.cookies[who])
    return hub.get('/api/v1/admin/health/reports')


def test_a_player_reports_from_the_table_and_only_the_admin_reads_it(live):
    rid = 'b7c1a7e2-5f43-4a43-9a62-4e3a1f0b7c11'
    assert report(live, 'alice', text='Le dé ne roule pas.', request_id=rid)['status'] == 'sent'
    report(live, 'gm', screen='host')  # phrase facultative, depuis la console de l'hôte
    # Hors de la partie, refusé ; écran inconnu ou phrase trop longue, refusés avant tout envoi.
    report(live, 'outsider', 404)
    report(live, 'alice', 422, screen='tv')
    report(live, 'alice', 422, text='x' * 1001)
    response = admin_reports(live, 'outsider')
    assert response.status_code == 200, response.text
    items = [item for group in response.json()['groups'] for item in group['items']]
    first = next(item for item in items if item['username'] == 'alice')
    assert first['session_id'] == 'session/' + live.session_id and first['screen'] == 'player'
    assert first['text'] == 'Le dé ne roule pas.' and first['logs'] == {'request_id': rid}
    assert {item['screen'] for item in items} == {'player', 'host'}
    # Le joueur ne lit pas les signalements ; la table ne les renvoie sur aucun écran.
    assert admin_reports(live, 'alice').status_code == 403


# ---- v1.1 : capteur de bugs (ME-17 à ME-20) ----
JPEG = 'data:image/jpeg;base64,' + base64.b64encode(b'\xff\xd8\xff\xe0' + b'\x00' * 32).decode()
STATE = {'viewport': {'width': 390, 'height': 844, 'ratio': 3.0}, 'browser': 'Mozilla/5.0 (iPhone)',
         'errors': [{'at': '2026-12-21T10:00:00.000Z', 'text': '503 service_unavailable r-1'}],
         'events': [{'at': '2026-12-21T09:59:58.000Z', 'text': 'roll.result'}]}


def test_the_table_forwards_the_capture_the_state_and_its_version_and_returns_the_number(live, monkeypatch):
    monkeypatch.setenv('RPG_VERSION', 'table-2026.12.21')
    first = report(live, 'alice', capture=JPEG, state=STATE)
    assert first['status'] == 'sent' and isinstance(first['number'], int)
    second = report(live, 'gm', screen='gm', state=STATE)  # capture décochée
    assert second['number'] == first['number'] + 1
    items = {item['number']: item for group in admin_reports(live, 'outsider').json()['groups']
             for item in group['items']}
    assert items[first['number']]['capture'] is True and items[second['number']]['capture'] is False
    assert items[first['number']]['state'] == STATE | {'version': 'table-2026.12.21'}
    from fastapi.testclient import TestClient
    hub = TestClient(live.hub, base_url='https://hub.jdr.yvenat.eu')
    route = f"/api/v1/admin/health/reports/{first['number']}/capture"
    hub.cookies.set(live.hub.state.settings.cookie_name, live.cookies['outsider'])
    assert hub.get(route).headers['content-type'] == 'image/jpeg'
    hub.cookies.set(live.hub.state.settings.cookie_name, live.cookies['alice'])
    assert hub.get(route).status_code == 403  # ME-20 : l'admin seul


def test_the_table_lets_nothing_else_through(live):
    # Champ inconnu dans l'état (jeton, stockage local…), version choisie par l'écran, capture qui n'est pas une image.
    report(live, 'alice', 422, state=STATE | {'token': 'abc'})
    report(live, 'alice', 422, state=STATE | {'version': 'x'})
    report(live, 'alice', 422, capture='data:text/html;base64,PHNjcmlwdD4=')
    report(live, 'alice', 422, capture='data:image/png;base64,' + base64.b64encode(b'<svg/>').decode())
