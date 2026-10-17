"""Independent refusal when authority changes while media bytes are in flight."""
import httpx

from tests.test_media_events import media, command, live
from tests.test_rooms import auth, path


def test_unpublication_during_file_transfer_returns_no_bytes(media):
    live, service, ref, value, _ = media
    route = path(live, 'media')
    assert live.client.post(route, headers=auth(live), json=command(ref)).status_code == 200

    def remote(request):
        if request.url.path.endswith('/file'):
            value['revealed'] = False
            return httpx.Response(200, content=b'data', headers={'content-type': value['mime']})
        return httpx.Response(200, json=value)

    service.sources.transport = httpx.MockTransport(remote)
    response = live.client.get(route + '/' + ref.split('/')[-1] + '/file', headers=auth(live, 'alice'))
    assert response.status_code in (404, 422)
    assert response.content != b'data'


def test_voice_optout_during_file_transfer_returns_no_bytes(media):
    from sqlmodel import Session
    from rpg_hub.core.sessions import GameSession
    live, service, ref, value, _ = media
    value.update(type='voice', mime='audio/wav')
    with Session(live.accounts.engine) as db:
        session = db.get(GameSession, 'session/' + live.session_id)
        session.voice_enabled = True
        db.add(session)
        db.commit()
    route = path(live, 'media')
    assert live.client.post(route, headers=auth(live), json=command(ref, kind='voice')).status_code == 200

    def remote(request):
        if request.url.path.endswith('/file'):
            with Session(live.accounts.engine) as db:
                session = db.get(GameSession, 'session/' + live.session_id)
                session.voice_enabled = False
                db.add(session)
                db.commit()
            return httpx.Response(200, content=b'data', headers={'content-type': value['mime']})
        return httpx.Response(200, json=value)

    service.sources.transport = httpx.MockTransport(remote)
    response = live.client.get(route + '/' + ref.split('/')[-1] + '/file',
        headers=auth(live, 'alice') | {'X-Voice-Consent': 'true'})
    assert response.status_code == 409
    assert response.content != b'data'
