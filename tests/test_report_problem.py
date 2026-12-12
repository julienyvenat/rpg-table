"""Messages d'erreur guidés, lot 4 : « Signaler un problème » depuis la table (ME-8 à ME-10), face au vrai hub.

La table authentifie le joueur, puis transmet au hub avec son jeton de service ; le signalement apparaît dans la page
admin (relié aux journaux du moment) et nulle part ailleurs."""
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
    assert report(live, 'alice', text='Le dé ne roule pas.', request_id=rid) == {'status': 'sent'}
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
