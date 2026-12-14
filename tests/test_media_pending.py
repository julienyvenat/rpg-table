"""Messages d'erreur guidés, lot 2 (ME-12, ME-13) : image de scène en échec — remplacement, regénération en
arrière-plan chez rpg-media, puis vraie image dès qu'elle est prête. Seul rpg-media est simulé ; hub réel."""
from uuid import uuid4

import httpx
import pytest

from rpg_table.auth import bearer
from rpg_table.sources import Sources
from tests.test_rooms import auth, live, path, resume


class Media:
    """rpg-media minimal : un job qui échoue d'abord, sa regénération, l'asset produit et sa révélation."""

    def __init__(self, campaign):
        self.campaign = campaign
        self.jobs, self.calls, self.fail_next, self.regenerations = {}, [], 1, []
        self.asset = str(uuid4())
        self.value = {'id': 'asset/' + self.asset, 'type': 'scene', 'mime': 'image/png', 'size_bytes': 4,
                      'campaign_ref': campaign, 'universe_ref': 'codex:universe/aria',
                      'url': '/api/v1/assets/' + self.asset + '/file', 'revealed': False, 'visibility_version': 1,
                      'provenance': {'license': 'CC0', 'prompt': 'GM_SECRET_PROMPT'}}

    def job(self, status):
        ident = str(uuid4())
        self.jobs[ident] = {'id': 'job/' + ident, 'status': status, 'asset_ids': [], 'error_code': None}
        return ident

    def __call__(self, request):
        self.calls.append((request.method, request.url.path))
        route = request.url.path
        if route.startswith('/api/v1/jobs/'):
            ident = route.split('/')[4]
            if route.endswith('/regenerate'):
                import json
                self.regenerations.append(json.loads(request.content or b'{}'))
                again = self.job('queued')
                self.jobs[ident]['regenerated_by'] = 'job/' + again
                return httpx.Response(202, json=self.jobs[again])
            job = self.jobs.get(ident)
            if job is None:
                return httpx.Response(404, json={})
            if job['status'] == 'queued':
                if self.fail_next:
                    self.fail_next -= 1
                    job.update(status='failed', error_code='provider_unavailable')
                else:
                    job.update(status='done', asset_ids=['asset/' + self.asset])
            return httpx.Response(200, json=job)
        if route.endswith('/visibility'):
            self.value.update(revealed=True, visibility_version=2)
            return httpx.Response(200, json={'revealed': True})
        if route.endswith('/file'):
            return httpx.Response(200, content=b'data', headers={'content-type': 'image/png'})
        return httpx.Response(200, json=self.value)


@pytest.fixture
def pending(live):
    remote = Media(live.campaign.id)
    sources = Sources(live.settings, transport=httpx.MockTransport(remote))

    async def token(*args, **kwargs):
        return 'UNIT_MACHINE_TOKEN'
    sources._token = token
    live.app.state.rooms.sources = sources
    live.app.state.media_events.sources = sources
    return live, remote


def until(socket, kind, limit=60):
    for _ in range(limit):
        event = socket.receive_json()
        if event['type'] == kind:
            return event
    raise AssertionError('Expected ' + kind)


def test_failed_image_shows_the_replacement_then_the_regenerated_image(pending, monkeypatch):
    live, remote = pending
    monkeypatch.setattr('rpg_table.media_recovery.WAIT', 0)
    job = remote.job('queued')
    body = {'operation_id': str(uuid4()), 'job_ref': 'media:job/' + job, 'kind': 'scene'}
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice)
        receipt = live.client.post(path(live, 'media'), headers=auth(live), json=body)
        assert receipt.status_code == 200, receipt.text
        waiting = until(alice, 'media.pending')
        assert waiting['payload'] == {'pending_id': receipt.json()['pending_id'], 'kind': 'scene'}
        # La partie continue : le joueur a le visuel de remplacement, la vraie image arrive dès qu'elle est prête.
        ready = until(alice, 'media.published')
        assert ready['payload']['pending_id'] == receipt.json()['pending_id']
        assert ready['payload']['asset_ref'] == 'media:asset/' + remote.asset
        assert 'GM_SECRET' not in str(ready) and 'provider_unavailable' not in str(waiting) + str(ready)
    assert ('POST', f'/api/v1/jobs/{job}/regenerate') in remote.calls
    # Toujours la campagne de la partie : rpg-media refuse un job d'ailleurs.
    assert remote.regenerations == [{'campaign_ref': live.campaign.id}]
    assert any(method == 'PATCH' and route.endswith('/visibility') for method, route in remote.calls)
    listing = live.client.get(path(live, 'media'), headers=auth(live, 'alice')).json()
    assert listing['pending'] == [] and listing['items'][0]['media']['asset_ref'] == 'media:asset/' + remote.asset
    url = path(live, 'media/' + remote.asset + '/file')
    assert live.client.get(url, headers=auth(live, 'alice')).content == b'data'
    # Même opération : même reçu, rien de plus.
    assert live.client.post(path(live, 'media'), headers=auth(live), json=body).json() == receipt.json()


def test_host_continues_without_the_image_and_roles(pending, monkeypatch):
    live, remote = pending
    monkeypatch.setattr('rpg_table.media_recovery.WAIT', 0)
    monkeypatch.setattr('rpg_table.media_recovery.BACKOFF', (30,))
    remote.fail_next = 99  # rpg-media n'y arrive pas
    job = remote.job('queued')
    body = {'operation_id': str(uuid4()), 'job_ref': 'media:job/' + job, 'kind': 'scene'}
    assert live.client.post(path(live, 'media'), headers=auth(live, 'alice'), json=body).status_code == 403
    assert live.client.post(path(live, 'media'), headers=auth(live), json=body | {'kind': 'token'}).status_code == 422
    assert live.client.post(path(live, 'media'), headers=auth(live), json={'operation_id': str(uuid4()), 'kind': 'scene'}).status_code == 422
    ident = live.client.post(path(live, 'media'), headers=auth(live), json=body).json()['pending_id'].split('/')[1]
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice)
        # Abandon après les regénérations permises : le remplacement reste, sans aucun détail technique.
        dropped = until(alice, 'media.dropped')
        assert dropped['payload'] == {'pending_id': 'pending/' + ident, 'reason': 'failed'}
    assert sum(1 for call in remote.calls if call[1].endswith('/regenerate')) == 2
    # Une autre image attendue : l'hôte choisit de continuer sans elle ; joueur et TV ne le peuvent pas.
    remote.fail_next = 0
    remote.jobs.clear()
    second = remote.job('running')
    ident = live.client.post(path(live, 'media'), headers=auth(live), json=body | {
        'operation_id': str(uuid4()), 'job_ref': 'media:job/' + second}).json()['pending_id'].split('/')[1]
    route = path(live, f'media/pending/{ident}/drop')
    assert live.client.get(path(live, 'media'), headers=auth(live, 'alice')).json()['pending'][0]['pending_id'] == 'pending/' + ident
    assert live.client.post(route, headers=auth(live, 'alice'), json={'operation_id': str(uuid4())}).status_code == 403
    assert live.client.post(path(live, f'media/pending/{ident}/retry'), headers=auth(live, 'alice'),
                            json={'operation_id': str(uuid4())}).status_code == 403
    assert live.client.post(path(live, f'media/pending/{uuid4()}/drop'), headers=auth(live),
                            json={'operation_id': str(uuid4())}).status_code == 404
    result = live.client.post(route, headers=auth(live), json={'operation_id': str(uuid4())})
    assert result.status_code == 200 and result.json()['status'] == 'dropped'
    assert live.client.post(route, headers=auth(live), json={'operation_id': str(uuid4())}).json()['status'] == 'dropped'
    assert live.client.get(path(live, 'media'), headers=auth(live, 'alice')).json()['pending'] == []
    events = live.client.get(path(live, 'events'), headers=auth(live, 'alice')).json()['items']
    assert [e['payload']['reason'] for e in events if e['type'] == 'media.dropped'] == ['failed', 'host']
