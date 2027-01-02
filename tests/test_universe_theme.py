"""Thème de l'univers de la partie (CDC « Direction artistique par univers », lot 6) : lu au codex par la route qui ne rend
que le thème, gardé 5 minutes, la charte quand le codex ne répond pas ; le client ne reçoit que des valeurs sûres."""
import json
from types import SimpleNamespace

import httpx
import pytest

from rpg_table.sources import Sources, clean_theme
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)

THEME = {"accent": "#5fedff", "accent_strong": "#d1f9ff", "accent_soft": "#5fedff26", "on_accent": "#16161a",
         "title_font": "Tektur"}
CONTEXT = {'campaign_ref': 'campaign/a', 'universe_ref': 'codex:universe/stars', 'edition_id': 'srd-5.2.1'}


@pytest.fixture
def anyio_backend():
    return 'asyncio'


def sources(tmp_path, answer):
    secret = tmp_path / 'secret'
    secret.write_text('x' * 64)
    secret.chmod(0o600)
    calls = []

    def upstream(request):
        if request.url.host == 'hub.example':
            body = json.loads(request.content)
            assert (body['service'], body['audience'], body['scopes']) == ('table', 'rpg-codex', ['codex:read'])
            return httpx.Response(200, json={'access_token': 'codex-token', 'expires_in': 300})
        calls.append(request)
        assert request.headers['authorization'] == 'Bearer codex-token'
        return answer(request)
    settings = SimpleNamespace(hub_origin='https://hub.example', hub_secret_file=secret, development=False,
                               codex_origin='https://codex.example')
    return Sources(settings, transport=httpx.MockTransport(upstream)), calls


@pytest.mark.anyio
async def test_the_theme_is_read_from_the_theme_route_and_kept(tmp_path):
    table, calls = sources(tmp_path, lambda request: httpx.Response(200, json={
        'universe_id': 'universe/stars', 'campaign_ref': 'campaign/a', 'theme': THEME}))
    assert await table.theme(CONTEXT, 'rid') == THEME
    assert await table.theme(CONTEXT, 'rid') == THEME
    assert len(calls) == 1  # gardé : l'entrée suivante n'attend pas le codex
    assert calls[0].url.path == '/api/v1/universes/stars/art-direction/theme'
    assert calls[0].url.params['campaign_ref'] == 'campaign/a'


@pytest.mark.anyio
async def test_no_sheet_or_a_silent_codex_gives_the_charter(tmp_path):
    empty = dict.fromkeys(THEME)
    table, calls = sources(tmp_path, lambda request: httpx.Response(200, json={'theme': empty}))
    assert await table.theme(CONTEXT, 'rid') is None
    down, _ = sources(tmp_path, lambda request: httpx.Response(503, json={'error': {'code': 'service_unavailable'}}))
    assert await down.theme(CONTEXT, 'rid') is None
    assert await table.theme({**CONTEXT, 'universe_ref': 'codex:universe/../x'}, 'rid') is None
    assert len(calls) == 1


@pytest.mark.parametrize('value', [
    None, 'theme', {'accent': 'red'}, {**THEME, 'accent': 'url(x)', 'title_font': None},
    {**THEME, 'accent_soft': None, 'title_font': None}, {'title_font': "x;} body{color:red"}])
def test_an_invalid_theme_gives_the_charter(value):
    assert clean_theme(value) is None


def test_a_half_theme_keeps_only_what_is_valid():
    """Un accent va avec ses variantes, jamais à moitié ; la police reste si elle est valide."""
    assert clean_theme({**THEME, 'accent_strong': 'nope'}) == {**dict.fromkeys(THEME), 'title_font': 'Tektur'}
    assert clean_theme({**THEME, 'title_font': 'Comic; Sans'}) == {**THEME, 'title_font': None}
    assert clean_theme({**THEME, 'extra': 'gm secret'}) == THEME


async def none():
    return None


def test_the_theme_reaches_the_screen_after_it_joins(live):  # noqa: F811
    """Bout en bout avec le vrai hub : la table lit le thème de l'univers de la partie et l'envoie à l'écran qui entre."""
    rooms, asked = live.app.state.rooms, []

    async def theme(context, rid):
        asked.append(context)
        return THEME
    rooms.sources.theme = theme
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice)
        assert until(alice, 'session.theme')['payload'] == THEME
    rooms.sources.theme = lambda context, rid: none()  # fiche retirée : la charte revient à la reconnexion
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice)
        assert until(alice, 'session.theme')['payload'] is None
    assert asked and asked[0]['universe_ref'].startswith('codex:universe/') and asked[0]['campaign_ref']

